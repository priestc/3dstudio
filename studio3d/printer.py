"""The printer: status and print start over MQTT, files over FTPS. Needs LAN-only mode with Developer Mode on.

Protocol facts from the community's write-ups (OpenBambuAPI, open-bamboo-networking, Bambuddy); Bambu doesn't document it."""
import ftplib
import json
import logging
import random
import socket
import ssl
import struct
import threading
import time

import paho.mqtt.client as mqtt

from . import db

log = logging.getLogger(__name__)
BUSY = {"RUNNING", "PREPARE", "PAUSE", "SLICING"}
EXTERNAL = {254: 1, 255: 2}                      # spool holders: 254 feeds the left nozzle, 255 the right


class PrinterError(RuntimeError):
    pass


def _tls():
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE          # the printer signs its own certificate
    return c


def family(material):
    """PLA for PLA-CF, PLA Silk and so on."""
    return (material or "").upper().split("-")[0].split(" ")[0]


def same_filament(material, spool):
    return family(material) == family(spool["material"]) and ("-CF" in material.upper()) == ("-CF" in spool["preset"].upper())


def _apart(a, b):
    """How far apart two #rrggbb colours are. The printer's are picked from a short list, so they're rarely exact."""
    return sum((int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) ** 2 for i in (1, 3, 5)) ** .5


def discover(seconds=12):
    """(address, serial, model) from the printer's own announcements on the network, or None."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    try:
        s.bind(("", 2021))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4sl", socket.inet_aton("239.255.255.250"), socket.INADDR_ANY))
        end = time.time() + seconds
        while (left := end - time.time()) > 0:
            s.settimeout(left)
            data, addr = s.recvfrom(4096)
            h = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in data.decode(errors="replace").splitlines())}
            if "bambulab" in h.get("nt", "") and h.get("usn"):
                return {"ip": addr[0], "serial": h["usn"], "model": h.get("devmodel.bambu.com", "")}
    except OSError:
        pass
    finally:
        s.close()
    return None


class ImplicitFTPS(ftplib.FTP_TLS):
    """TLS from the first byte, and the data channel resumes the control channel's session, as the printer requires."""

    def connect(self, host="", port=990, timeout=30, source_address=None):
        self.host, self.port, self.timeout = host, port, timeout
        raw = socket.create_connection((host, port), timeout)
        self.af = raw.family
        self.sock = self.context.wrap_socket(raw, server_hostname=host)
        self.file = self.sock.makefile("r", encoding=self.encoding)
        self.welcome = self.getresp()
        return self.welcome

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        return self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session), size


def upload(ip, code, path, name):
    size = path.stat().st_size
    ftp = ImplicitFTPS(context=_tls())
    try:
        ftp.connect(ip)
        ftp.login("bblp", code)
        ftp.prot_p()
        with open(path, "rb") as f, ftp.transfercmd(f"STOR {name}") as conn:
            while chunk := f.read(1 << 18):
                conn.sendall(chunk)
            conn.settimeout(20)
            try:                                 # end the encryption properly, or the printer takes the file for cut off (426)
                conn.unwrap()
            except OSError:                      # not every firmware answers: the size check below decides
                pass
        try:                                     # the printer can be slow to confirm, or not do it at all: the size decides
            ftp.sock.settimeout(60)
            ftp.voidresp()
        except (OSError, EOFError):
            pass
    except ftplib.error_perm as e:
        if str(e).startswith("530"):
            raise PrinterError("The printer refused the access code. Check it in Settings.") from None
        raise PrinterError(f"The printer wouldn't take the file ({e}). Is there a USB stick in it with free space?") from None
    except (OSError, EOFError, ftplib.Error) as e:
        raise PrinterError(f"Sending the file to the printer at {ip} failed: {e}") from None
    finally:
        ftp.close()
    check = ImplicitFTPS(context=_tls())
    try:
        check.connect(ip)
        check.login("bblp", code)
        check.voidcmd("TYPE I")
        got = check.size(name)
    except (OSError, EOFError, ftplib.Error) as e:
        raise PrinterError(f"Couldn't check the file on the printer: {e}") from None
    finally:
        check.close()
    if got != size:
        raise PrinterError(f"Only {got} of {size} bytes reached the printer")


class Printer:
    def __init__(self):
        self.lock, self.client, self.data = threading.RLock(), None, {}
        self.connected, self.error, self.seen, self.refused = False, None, 0, None
        self.matched = {}                        # slot id -> the filament it had when a spool was last looked for

    # ---- connection
    def start(self):
        with self.lock:
            if self.client:
                self.client.disconnect()
                self.client.loop_stop()
            self.client, self.connected, self.data, self.error = None, False, {}, None
            ip, serial, code = (db.setting(k) for k in ("ip", "serial", "code"))
            if not (ip and serial and code):
                self.error = "Set up the printer in Settings."
                return
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"3dstudio-{random.randrange(1 << 32):08x}")
            c.username_pw_set("bblp", code)
            c.tls_set_context(_tls())
            c.on_connect, c.on_disconnect, c.on_message = self._up, self._down, self._message
            c.on_connect_fail = lambda *_: setattr(self, "error", f"No answer from the printer at {ip}. Is it on?")
            c.reconnect_delay_set(2, 60)
            self.serial, self.client, self.error = serial, c, f"Connecting to {ip}…"
            c.connect_async(ip, 8883, keepalive=30)
            c.loop_start()

    def _up(self, c, _, flags, reason, props):
        if reason.is_failure:
            self.error = "The printer refused the access code. Check it in Settings." if "auth" in str(reason).lower() or "user" in str(reason).lower() else f"The printer refused the connection: {reason}"
            return
        self.connected, self.error = True, None
        c.subscribe(f"device/{self.serial}/report")
        self.send({"pushing": {"sequence_id": "0", "command": "pushall"}})

    def _down(self, c, _, flags, reason, props):
        if self.connected:
            self.error = "Lost the connection to the printer. Trying again…"
        self.connected = False

    def send(self, msg):
        self.client.publish(f"device/{self.serial}/request", json.dumps(msg))

    def _message(self, c, _, msg):
        try:
            p = json.loads(msg.payload).get("print")
            if isinstance(p, dict):
                self.report(p)
        except Exception:
            log.exception("printer message")

    # ---- status
    def report(self, p):
        """Merge a report: the printer sends everything once, then only changes."""
        with self.lock:
            self.seen = time.time()
            if p.get("command") == "project_file":
                if str(p.get("result", "")).lower() in ("fail", "failed"):
                    self.refused = p.get("reason") or "no reason given"
                return
            if p.get("command") not in (None, "push_status"):
                return
            units = (p.get("ams") or {}).get("ams")
            if units is not None:
                old = {u.get("id"): u for u in self.data.get("ams", {}).get("ams", [])}
                for u in units:
                    trays = {t.get("id"): t for t in old.get(u.get("id"), {}).get("tray", [])}
                    # a slot reported with nothing but its id has been emptied
                    new = [t if set(t) <= {"id", "state"} else trays.get(t.get("id"), {}) | t for t in u.get("tray", [])]
                    seen = {t.get("id") for t in new}
                    old[u.get("id")] = old.get(u.get("id"), {}) | u | {"tray": new + [t for i, t in trays.items() if i not in seen]}
                p = p | {"ams": self.data.get("ams", {}) | p["ams"] | {"ams": list(old.values())}}
            elif "ams" in p:
                p = p | {"ams": self.data.get("ams", {}) | (p["ams"] or {})}
            self.data.update(p)
            state = {k: self.data.get(k) for k in ("gcode_state", "subtask_name", "subtask_id", "mc_percent", "print_error")}
        if "ams" in p or "vir_slot" in p:
            self.match_spools()
        track(**state)

    def match_spools(self):
        """Link newly loaded filament to the spool it must be. When several fit, or none, the page asks."""
        for s in self.slots():
            now = (s["material"], s["color"])
            if self.matched.get(s["id"]) == now:
                continue                         # looked at already: don't undo a choice made on the page
            self.matched[s["id"]] = now
            spools = db.spools()
            if not s["material"] or any(x["slot"] == str(s["id"]) for x in spools):
                continue
            fit = [x for x in spools if not x["slot"] and same_filament(s["material"], x) and s["color"] and _apart(s["color"], x["color"]) < 90]
            near = min((_apart(s["color"], x["color"]) for x in fit), default=0)
            fit = [x for x in fit if _apart(s["color"], x["color"]) < near + 30]            # black isn't dark brown
            if len(fit) == 1:
                db.run("update spools set slot=? where id=? and slot is null", str(s["id"]), fit[0]["id"])

    def unknown(self):
        """Loaded slots whose spool isn't known, or is of another material than the printer says."""
        spools = {x["slot"]: x for x in db.spools() if x["slot"]}
        return [s for s in self.slots() if s["material"] and not (str(s["id"]) in spools and family(s["material"]) == family(spools[str(s["id"])]["material"]))]

    def slots(self):
        """Every place filament can be loaded: id, name, nozzle it feeds, and what the printer thinks is in it."""
        out = []
        for u in self.data.get("ams", {}).get("ams", []):
            try:
                uid, info = int(u["id"]), int(str(u.get("info", "0")), 16)
            except (KeyError, ValueError):
                continue
            side = info >> 8 & 0xF
            nozzle = {0: 2, 1: 1}.get(side)                    # extruder 0 is the right one
            for t in u.get("tray", []):
                n = int(t.get("id", 0))
                out.append({"id": uid if uid >= 128 else 4 * uid + n, "name": f"AMS HT {uid - 127}" if uid >= 128 else f"AMS {uid + 1}, slot {n + 1}",
                            "nozzle": nozzle, "ams": uid, "tray": 0 if uid >= 128 else n, "material": t.get("tray_type", ""), "color": "#" + t["tray_color"][:6] if t.get("tray_color") else None})
        ext = self.data.get("vir_slot") or []
        for i, nozzle in EXTERNAL.items():
            t = next((t for t in ext if str(t.get("id")) == str(i)), {})
            out.append({"id": i, "name": f"Spool holder, {'left' if nozzle == 1 else 'right'} nozzle", "nozzle": nozzle, "ams": i, "tray": 0,
                        "material": t.get("tray_type", ""), "color": "#" + t["tray_color"][:6] if t.get("tray_type") and t.get("tray_color") else None})
        return out

    def slot(self, sid):
        return next((s for s in self.slots() if str(s["id"]) == str(sid)), None)

    def status(self):
        d = self.data
        dev = None
        if d.get("fun"):
            try:
                dev = int(str(d["fun"]), 16) & 0x20000000 == 0
            except ValueError:
                pass
        return {"connected": self.connected and bool(d), "error": self.error or (None if d else "Waiting for the printer's first report…"), "state": d.get("gcode_state"),
                "title": d.get("subtask_name"), "percent": d.get("mc_percent"), "minutes": d.get("mc_remaining_time"), "layer": d.get("layer_num"), "layers": d.get("total_layer_num"),
                "developer": dev, "faults": len(d.get("hms") or []), "slots": self.slots()}

    # ---- printing
    def ready(self):
        st = self.status()
        if not st["connected"]:
            raise PrinterError(st["error"] or "The printer isn't connected.")
        if st["state"] in BUSY:
            raise PrinterError("The printer is busy with another print.")
        if st["developer"] is False:
            raise PrinterError("Developer Mode is off, so the printer refuses prints from 3D Studio. Turn it on at the printer: Settings, LAN Only Mode, Developer Mode.")

    def print_file(self, path, name, slot, subtask, started):
        self.ready()
        upload(db.setting("ip"), db.setting("code"), path, name)
        self.ready()                             # the upload takes a while
        external = slot["id"] in EXTERNAL
        self.refused = None
        self.send({"print": {
            "sequence_id": "20000", "command": "project_file", "param": "Metadata/plate_1.gcode", "url": f"ftp://{name}", "file": name, "md5": "",
            "bed_type": "auto", "timelapse": False, "bed_leveling": False, "auto_bed_leveling": 2, "flow_cali": False, "extrude_cali_flag": 2, "extrude_cali_manual_mode": 0,
            "nozzle_offset_cali": 2, "vibration_cali": True, "layer_inspect": False, "use_ams": not external,
            "ams_mapping": [-1 if external else slot["id"]], "ams_mapping2": [{"ams_id": slot["ams"], "slot_id": slot["tray"]}],
            "subtask_name": name.removesuffix(".gcode.3mf"), "profile_id": "0", "project_id": subtask, "subtask_id": subtask, "task_id": subtask}})
        end = time.time() + 120
        while time.time() < end:
            if self.refused:
                raise PrinterError(f"The printer refused the print: {self.refused}")
            if started():
                return
            time.sleep(0.5)
        raise PrinterError("The file reached the printer, but it didn't start within 2 minutes. Look at its screen before trying again.")


def track(gcode_state=None, subtask_name=None, subtask_id=None, mc_percent=None, print_error=None):
    """Follow the running job, ours or one started from somewhere else, and count its filament when it ends."""
    if not gcode_state:
        return
    job = db.row("select * from jobs where state in ('sending', 'printing') order by id desc limit 1")
    pct = float(mc_percent or 0)
    if job:
        same = subtask_name == job["subtask"] and (job["revision_id"] or str(subtask_id) in (job["message"] or ""))
        if same and gcode_state in BUSY:
            if job["state"] == "sending" or pct != job["progress"]:
                db.run("update jobs set state='printing', progress=?, started=coalesce(started, ?) where id=? and state in ('sending', 'printing')", pct, time.time(), job["id"])
            return
        if job["state"] == "sending":
            return                               # still showing the print before it
        if same and gcode_state == "FINISH":
            db.finish_job(job["id"], "finished", None)
        elif same and gcode_state in ("FAILED", "IDLE"):
            db.finish_job(job["id"], "failed", f"Stopped at {job['progress']:.0f}%", job["progress"] / 100)
        elif not same and gcode_state in BUSY | {"FINISH", "FAILED"}:
            db.finish_job(job["id"], "failed", "3D Studio lost track of this print. Correct its filament if needed.", job["progress"] / 100)
        return
    if gcode_state in BUSY and subtask_name:
        db.run("insert into jobs(title, parts, state, progress, created, started, subtask, message) values(?,?,?,?,?,?,?,?)", subtask_name, "[]", "printing", pct, time.time(), time.time(), subtask_name,
               f"Started outside 3D Studio (id {subtask_id})")
