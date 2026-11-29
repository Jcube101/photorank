# deploy/: PhotoRank's systemd units on the Pi

| File | Installed as | What it does |
|---|---|---|
| `photorank.service` | `/etc/systemd/system/photorank.service` | The API on `127.0.0.1:8007`. Since Full shoot (B1) it also creates the photo store: `StateDirectory=photorank`, `StateDirectoryMode=0700`, `UMask=0077`; and it has a private `/tmp` (`PrivateTmp=true`), so Quick pick's uploads in flight are invisible to the Pi's other services. |
| `photorank-sweep.service` | `/etc/systemd/system/photorank-sweep.service` | A oneshot, as `jcube`: `python -m api.shoot_store sweep`. Deletes every shoot whose first upload was 6 days 22 hours ago or more. Standard library only, no `.env`. It can write only to its state directory (`ProtectSystem=strict`, `ProtectHome=read-only`). |
| `photorank-sweep.timer` | `/etc/systemd/system/photorank-sweep.timer` | Starts the sweep every hour, on the hour (`OnCalendar=hourly`). `Persistent=true`: an hour missed while the Pi was off runs at the next boot. |

These files are the source of truth: change them here, then install them
again. The live units are copies, not links, so a `git pull` never changes a
running unit by itself.

## What the store holds

Full shoot's shrunk copies, and nothing else (docs/V2-PLAN.md §9.4, CLAUDE.md
privacy rule 6):

```
/var/lib/photorank/            drwx------ jcube  (systemd, StateDirectory)
  shoots/                      drwx------ jcube
    .store_version             -rw------- the layout ("1"); another value wipes the store
    .last_sweep                -rw------- empty; its mtime is the last successful sweep
    .lock                      -rw------- empty; flock'd by every change
    <shoot_id>/                drwx------ 32 random hex characters, made by the phone
      .created                 -rw------- empty; its mtime is the shoot's first upload
      <key>.jpg                -rw------- the phone's 1.5 MP JPEG, byte for byte
```

`key` is the first 32 hex characters of SHA-256 of `shoot_id + "/" + photo_id`,
so no filename is written anywhere. No scores, notes or metadata are stored, and
no endpoint returns a stored file. The API refuses any upload that isn't a
1.5 MP JPEG with no metadata (`api/shrunk_jpeg.py`).

A shoot goes when the phone sends `DELETE /shoot/{id}` ("New shoot"), or at the
first sweep after it is 6 days 22 hours old. Sweeps run hourly from the timer,
when the API starts, and before an upload if the last one is over an hour old.
So no copy is on disk at 7 days, even if one hourly run is missed.

## Install (once, for B1; again whenever a unit file changes)

From the live checkout, after the PR is merged and pulled:

```bash
cd ~/projects/photorank
sudo cp deploy/photorank.service deploy/photorank-sweep.service deploy/photorank-sweep.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart photorank.service            # creates /var/lib/photorank, sweeps at startup
sudo systemctl enable --now photorank-sweep.timer
```

`photorank.service` only gains four lines (`StateDirectory`, `StateDirectoryMode`, `UMask`, `PrivateTmp`); diff
it first if the live one may have been edited by hand:
`diff /etc/systemd/system/photorank.service deploy/photorank.service`.

## Check that it ran

```bash
systemctl list-timers photorank-sweep.timer        # NEXT and LAST run
systemctl status photorank-sweep.service           # last result: "status=0/SUCCESS"
journalctl -u photorank-sweep -n 5                  # "photorank sweep: deleted N shoot(s), kept M"
journalctl -u photorank -g "shoot sweep" -n 5       # the API's own sweeps (startup, before uploads)
PYTHONPATH=. ./venv/bin/python -m api.shoot_store status   # counts only: shoots, photos, bytes, ages
ls -la /var/lib/photorank /var/lib/photorank/shoots
curl -s http://127.0.0.1:8007/shoot/limits          # "sweep_ok": true
systemctl show photorank -p PrivateTmp -p StateDirectory -p UMask   # yes, photorank, 0077
```

`sweep_ok` turns false if no sweep has succeeded for 2 hours, or the last one
the API ran failed. Uploads then fail closed (503 `sweep_failed`), so a broken
sweep never keeps photos quietly. To run a sweep now:
`sudo systemctl start photorank-sweep.service`.

## Roll back past B1

The one-command rollback in CLAUDE.md checks out older code, which has no
`api/shoot_store.py`, so the timer would fail every hour. Before (or after)
rolling back past B1:

```bash
sudo systemctl disable --now photorank-sweep.timer
rm -rf /var/lib/photorank/shoots                    # every stored copy, at once
```

The older code ignores the new lines in `photorank.service`; leaving them is
harmless.
