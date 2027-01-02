# 3D Studio

See `README.md` for what it does and the `3d_prints/*/print.toml` format.

- Runs on **tank2** (`ssh tank2`) as the user service `3dstudio.service`, port 5075 behind nginx as `3dstudio.lan`.
- Deploy after a push: `ssh tank2 'pipx install --force git+https://github.com/priestc/3dstudio.git && systemctl --user restart 3dstudio'`. Check first that no print is being sent; a running print carries on, and is picked up again.
- After each prompt that changes something, commit, push to main and deploy, without asking. Run the tests first. If a change also needed smart-home, do the same there, committing only the files you changed.
- The printer's access code is in the database's `settings` table. Never print or commit it.
- A print is only ever started by the user pressing Print on the page. Don't start one from code or a shell.
- `printer.py` follows the community's description of Bambu's protocol. Developer Mode is needed: without it the printer ignores commands.
- Never swallow errors: whatever goes wrong with a project, a slice or a print is shown on the page.
- All 3D prints belong in this repo, also those for other projects (takeloom, smart-home): models in `designs/`, prints to offer in `3d_prints/`, with `project` set to what they're for. Pushing a raised `revision` offers it on the page.
- Raise `revision` only after the previous one has been printed (see `state` in `http://3dstudio.lan/api/state`). A change to something not printed yet keeps its number, and its parts' `since`.
- Parts that look alike get a name engraved in them, such as BAR and STEM, where it stays readable once assembled. If a part can't take text, the print's `notes` say how to tell it apart.
