"""The printer's own camera, as JPEG pictures. One ffmpeg reads its stream for everyone watching, and stops when nobody is."""
import os
import select
import subprocess
import tempfile
import threading
import time

from . import db

FPS, WIDTH = 3, 1280
IDLE, STALL = 10, 20                             # seconds: without a viewer, and without a picture


class CameraError(RuntimeError):
    pass


def command():
    """(ffmpeg's arguments, its input). The address goes in through stdin: in the arguments, every user of the machine could read the access code."""
    url = f"rtsps://bblp:{db.setting('code')}@{db.setting('ip')}:322/streaming/live/1"
    return (["ffmpeg", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe,file,crypto,data,rtsp,rtsps,rtp,srtp,udp,tcp,tls", "-f", "concat", "-safe", "0", "-i", "pipe:0",
             "-an", "-vf", f"fps={FPS},scale={WIDTH}:-2", "-q:v", "6", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"], f"file '{url}'\noption rtsp_transport tcp\n")


class Camera:
    def __init__(self):
        self.new, self.running, self.asked = threading.Condition(), False, 0
        self.frame, self.number, self.error = None, 0, None

    def picture(self, after=0, wait=15):
        """(number, jpeg): the next picture after the one numbered `after`."""
        with self.new:
            self.asked = time.time()
            if not self.running:
                self.running, self.frame, self.error = True, None, None
                threading.Thread(target=self._run, daemon=True).start()
            self.new.wait_for(lambda: self.error or (self.frame and self.number != after), wait)
            if self.error:
                raise CameraError(self.error)
            if not self.frame or self.number == after:
                raise CameraError("The printer's camera isn't sending a picture.")
            return self.number, self.frame

    def _run(self):
        error = None
        try:
            error = self._read()
        except FileNotFoundError:
            error = "ffmpeg isn't installed, which the camera needs."
        except Exception as e:
            error = f"The camera broke: {e}"
        finally:
            with self.new:
                self.running, self.frame, self.error = False, None, error
                self.new.notify_all()

    def _read(self):
        """Read pictures until nobody has asked for one in a while. Returns what went wrong, if anything."""
        args, address = command()
        with tempfile.TemporaryFile() as log:
            p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
            try:
                p.stdin.write(address.encode())
                p.stdin.close()
                buf, last = b"", time.time()
                while time.time() - self.asked < IDLE:
                    if time.time() - last > STALL:
                        return "The printer's camera stopped answering."
                    if not select.select([p.stdout], [], [], 1)[0]:
                        continue
                    data = os.read(p.stdout.fileno(), 1 << 18)
                    if not data:
                        p.wait(5)
                        log.seek(0)
                        why = log.read().decode(errors="replace").replace(db.setting("code") or "\0", "***").strip().splitlines()
                        return "The printer's camera can't be reached. On the printer, check that LAN Mode Liveview is on." + (f" ({why[-1][-200:]})" if why else "")
                    buf += data
                    while (end := buf.find(b"\xff\xd9")) >= 0:          # the end of a JPEG
                        with self.new:
                            self.frame, self.number = buf[:end + 2], self.number + 1
                            self.new.notify_all()
                        buf, last = buf[end + 2:], time.time()
            finally:
                p.kill()
                p.wait()
                p.stdout.close()
