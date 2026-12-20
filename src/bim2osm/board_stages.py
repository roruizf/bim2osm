"""One editor page with its two stages (M20b): F2.1 outlines and verticals, F2.2 rooms.

`Board` holds the two sessions (each one its own file, as always) and what joins them: closing F2.1 (freeze, schema
C1, F2.1 package, gate, room proposals) and going back to it. Closing is one job: it runs in a thread, reports its
steps, and either ends or leaves everything as it was (what it writes is copied first to `board-outline/backups/`;
a server killed half way restores it at the next start). Closing F2.2 is the same kind of job (Close F2.2): what
`board --integrate` does (integrate into the compile copy, the F2.2 package), then gate F2.2."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from shapely.geometry import Polygon

from bim2osm import atomic, package
from bim2osm.board_server import (
    Session,
    _rec,
    code_version,
    edited_envelope,
    fail_script,
    freeze_outlines,
    loaded_version,
    read_session,
    replayed,
)
from bim2osm.i18n import editor_texts
from bim2osm.layout import ORDER, SUBPHASES, package_name, phase_label, plans_of, schema_of
from bim2osm.rooms import room_polygon

SAME_M = 2e-4  # m: two outlines or verticals closer than this everywhere are the same (coordinates are kept to 0.1 mm)


# the command ends when the editor does (also killed): it must not go on writing after the next start put things back
CHILD = """import os, sys
try:
    import ctypes
    ctypes.CDLL(None).prctl(1, 9)
    if os.getppid() != int(sys.argv[1]):
        os._exit(9)
except (OSError, AttributeError):
    pass
from bim2osm.cli import main
sys.exit(main(sys.argv[2:]))"""


def run_cli(args: list[str]) -> str:
    """A bim2osm command in its own process (its memory is returned, the page keeps answering). Its output; the last
    lines of it as an error when it fails."""
    src = str(Path(__file__).resolve().parents[1])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH")) if p)}
    r = subprocess.run([sys.executable, "-c", CHILD, str(os.getpid()), *args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, check=False)
    if r.returncode != 0:
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        raise RuntimeError("\n".join(lines[-3:]) or f"exit {r.returncode}")
    return r.stdout


def _same(a: Polygon, b: Polygon) -> bool:
    return a.hausdorff_distance(b) < SAME_M and a.symmetric_difference(b).area < 1e-2


def _poly(ring, holes=()) -> Polygon:
    return Polygon(ring, list(holes or [])).buffer(0)


# -- freezing F2.1 as approved: Close F2.1 (Board.close) and `board --freeze-outlines` (cli.run_board) share these

def outline_as_approved(session: Session, lv: str) -> Polygon:
    """The outline of a storey as the F2.1 session holds it (edited or not)."""
    rec = edited_envelope(session, lv, force=True)
    return _poly(rec["polygon"], rec["holes"])


def force_outline(session: Session, lv: str) -> None:
    """Write work/B/<lv>-envelope.json with the session's outline even when nobody edited it (backed up first, as
    freeze_outlines does)."""
    f = session.out / f"{lv}-envelope.json"
    if f.exists():
        (session.dir / "backups").mkdir(exist_ok=True)
        shutil.copy2(f, session.dir / "backups" / f"{lv}-envelope-{datetime.now():%Y%m%d-%H%M%S}.json")
    atomic.write_text(f, json.dumps(edited_envelope(session, lv, force=True), indent=1, ensure_ascii=False))


def freeze_as_approved(session: Session) -> dict:
    """freeze_outlines, and an outline put back as it started with another one frozen before is frozen again as
    approved (the old file would win). The result of freeze_outlines plus "forced": those storeys."""
    r = freeze_outlines(session)
    forced = []
    for lv in r["unchanged"]:
        f = session.out / f"{lv}-envelope.json"
        if f.exists():
            rec = json.loads(f.read_text())
            if not _same(_poly(rec["polygon"], rec.get("holes")), outline_as_approved(session, lv)):
                force_outline(session, lv)
                forced.append(lv)
    return {**r, "forced": forced}


def not_as_approved(session: Session) -> list[str]:
    """Storeys whose compiled outline (work/B/levels.json) is not the one approved in the F2.1 session."""
    s = json.loads((session.out / "levels.json").read_text())
    return [lv for lv in session.levels
            if not _same(_poly(s["envelopes"][lv], (s.get("envelope_holes") or {}).get(lv)), outline_as_approved(session, lv))]


def schema_as_approved(session: Session, schema) -> tuple[str, list[str], list[str]]:
    """Run `schema` (a callable returning its output); an outline nobody edited is computed again from plan A and the
    storey below, so every storey compiled differently from what was approved is frozen as approved and the schema
    runs again. (output, storeys forced, storeys still different: the caller fails on them)."""
    out = schema()
    forced = not_as_approved(session)
    bad = forced
    if forced:
        for lv in forced:
            force_outline(session, lv)
        out += schema()
        bad = not_as_approved(session)
    return out, forced, bad


class Undo:
    """Closing F2.1 (or F2.2) and going back to F2.1 are all or nothing: what they write is copied first, a marker says
    which one is going on, and an interrupted one is put back at the next start. The compile copy that closing F2.2
    integrates into is not copied: it is derived, written again by every integration."""

    def __init__(self, project):
        self.root, self.lay, self.b = project.root, project.layout, schema_of(project.work)
        self.dir = self.b / "board-outline"
        self.marker = self.dir / "closing.json"
        self.reopened = self.dir / "reopened.json"

    def _single(self) -> list[Path]:
        return [self.lay.state, self.root / "README.md", self.dir / "session.json", self.b / "board" / "session.json", self.reopened,
                self.b / "board" / "room-names.json"]

    def snapshot(self, what: str, sid: str = "2.1") -> Path:
        """`sid`: the sub-phase whose approved folder and revisions the operation writes."""
        d = self.dir / "backups" / f"{datetime.now():%Y%m%d-%H%M%S}-before-{what}"
        i = 2
        while d.exists():
            d, i = d.with_name(f"{datetime.now():%Y%m%d-%H%M%S}-before-{what}-{i}"), i + 1
        (d / "B").mkdir(parents=True)
        for f in self.b.iterdir():
            if f.is_file():
                shutil.copy2(f, d / "B" / f.name)
        top = self.lay.subphase(sid)
        (d / "top").mkdir()
        for f in top.iterdir() if top.is_dir() else []:
            if f.is_file():
                shutil.copy2(f, d / "top" / f.name)
        single = {}
        for i, f in enumerate(self._single()):
            if f.exists():
                shutil.copy2(f, d / f"{i}-{f.name}")
                single[f.relative_to(self.root).as_posix()] = f"{i}-{f.name}"
        atomic.write_text(d / "snapshot.json", json.dumps({"single": single, "sid": sid, "revisions": self.lay.revision_numbers(sid)}, indent=1))
        atomic.write_text(self.marker, json.dumps({"backup": d.relative_to(self.root).as_posix(), "pid": os.getpid(), "what": what}))
        return d

    def restore(self, d: Path) -> None:
        """Everything as in the snapshot; what the interrupted operation left new is moved into it (`failed/`), not
        deleted. Interrupted itself, it starts again at the next start (the marker goes last)."""
        snap = json.loads((d / "snapshot.json").read_text())
        sid = snap.get("sid", "2.1")
        failed = d / "failed"
        failed.mkdir(exist_ok=True)
        top = self.lay.subphase(sid)
        for folder, saved in ((self.b, d / "B"), (top, d / "top")):
            for f in list(folder.iterdir()) if folder.is_dir() else []:
                if f.is_file() and not (saved / f.name).exists():
                    shutil.move(str(f), failed / f.name)
            for f in saved.iterdir():
                atomic.copy(f, folder / f.name)
        for n in self.lay.revision_numbers(sid):
            if n not in snap["revisions"]:
                shutil.move(str(self.lay.revision(sid, n)), failed / f"{sid}-{self.lay.rev_name(n)}")
        for f in self._single():
            rel = f.relative_to(self.root).as_posix()
            if rel in snap["single"]:
                atomic.copy(d / snap["single"][rel], f)
            elif f.exists():
                shutil.move(str(f), failed / f"{f.parent.name}-{f.name}")
        osm = self.lay.compile_osm
        if sid == "2.2" and osm.exists():  # the compile copy may hold the new rooms: its old OSM must not pass as theirs
            shutil.move(str(osm), failed / "compile-building.osm")
        self.marker.unlink(missing_ok=True)

    def recover(self) -> dict | None:
        """{what: close | close22 | reopen, copy}: an operation whose process died half way, put back as it was before it."""
        if not self.marker.exists():
            return None
        info = json.loads(self.marker.read_text())
        try:
            os.kill(int(info["pid"]), 0)
            alive = int(info["pid"]) != os.getpid()
        except (OSError, ValueError, KeyError):
            alive = False
        if alive:
            raise RuntimeError(f"another editor is closing {'Phase 4' if info.get('what') == 'close22' else 'Phase 3'} of this project "
                               f"(pid {info['pid']}): wait or stop it first")
        d = self.root / info["backup"]
        if not (d / "snapshot.json").exists():
            raise RuntimeError(f"an operation on {'Phase 4' if info.get('what') == 'close22' else 'Phase 3'} was interrupted and its copy is "
                               f"not here ({d}): open the project itself, not a copy")
        self.restore(d)
        return {"what": info.get("what", "close"), "copy": d.name}


def recover(project) -> str | None:
    """For the commands that read or write what the page does: the message of an interrupted operation put back."""
    got = Undo(project).recover() if project.layout.v1 else None
    return editor_texts({})(f"recovered.{got['what']}") + f" ({got['copy']})" if got else None


def _frozen(s: Session) -> Session:
    """A session as it is now, for a reader in another thread."""
    c = copy.copy(s)
    c.rooms, c.envs, c.plates = copy.deepcopy(s.rooms), copy.deepcopy(s.envs), copy.deepcopy(s.plates)
    c.s = {**s.s, "steps": copy.deepcopy(s.s["steps"])}
    c._strips = None
    return c


class Board:
    def __init__(self, project, reset_rooms: bool = False, run=run_cli):
        self.project, self.root, self.lay = project, project.root, project.layout
        self.t = editor_texts(project.cfg)
        self.b = schema_of(project.work)
        self.run = run
        self.job: dict | None = None
        self.thread: threading.Thread | None = None
        self._closed: tuple | None = None
        self._preview: dict | None = None
        self._wanted = -1
        self.undo = Undo(project)
        self.dir = self.undo.dir
        self.recovered = self.undo.recover()
        if not (self.b / "levels.json").exists():
            raise FileNotFoundError(f"no outline proposals yet: bim2osm run {self.root} --from 3")
        self.outline = Session(project, stage="outline")
        if (self.b / "board" / "session.json").exists() and not reset_rooms:
            read_session(self.b / "board" / "session.json")  # also while the rooms are locked
        self.rooms: Session | None = None
        self.worker: subprocess.Popen | None = None
        self._open_rooms(reset_rooms)
        self.prepare()

    # -- state
    def closed(self) -> bool:
        """F2.1 approved and not stale (log/state.yaml; read again only when the file changed)."""
        key = self.lay.state.stat().st_mtime_ns if self.lay.state.exists() else None
        if self._closed is None or self._closed[0] != key:
            st = package.read_state(self.lay)
            ok = lambda sid: SUBPHASES[sid]["gate"] in (st.get("gates") or {}) and sid not in (st.get("stale") or [])
            self._closed = (key, ok("2.1"), ok("2.2"))
        return self._closed[1]

    def closed22(self) -> bool:
        """F2.2 approved and not stale."""
        self.closed()
        return self._closed[2]

    def recovered_text(self, texts) -> str:
        return texts(f"recovered.{self.recovered['what']}") + f" ({self.recovered['copy']})"

    def missing_proposals(self) -> list[str]:
        return [lv["name"] for lv in self.project.cfg.get("levels", []) if lv["name"] in self.project.cfg.get("views", {})
                and not (self.b / f"{lv['name']}-rooms.json").exists()]

    def _open_rooms(self, reset: bool = False) -> None:
        self.rooms = None
        if not self.closed() or self.missing_proposals():
            return
        d = self.b / "board"
        d.mkdir(exist_ok=True)
        if reset and (d / "session.json").exists():
            self._keep(d / "session.json", "before-reset")
        self.rooms = Session(self.project, reset=reset, stage="rooms")
        self.rooms._axes, self.rooms.defer = self.outline._axes, self.preparing  # the same sheets and the same axes

    # -- wall axes and backdrops of every storey, prepared by a process of its own (the page is never blocked by them)
    def prepare(self) -> None:
        self.stop()
        self.outline._axes.clear()  # an outline may have changed
        self.outline.defer = self.preparing
        if self.rooms is not None:
            self.rooms._axes, self.rooms.defer = self.outline._axes, self.preparing
        if all(self.outline.axes(lv, wait=False) is not None and self.outline.backdrop(lv, wait=False) is not None for lv in self.outline.levels):
            return
        self.progress = self.dir / "prepare.json"
        for f in (self.progress, self.progress.with_suffix(".want")):
            f.unlink(missing_ok=True)
        src = str(Path(__file__).resolve().parents[1])
        self.worker = subprocess.Popen([sys.executable, "-c", "import sys; from bim2osm.board_server import prepare; prepare(*sys.argv[1:])",
                                        str(self.root), str(self.progress)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH")) if p)})

    def preparing(self) -> bool:
        return self.worker is not None and self.worker.poll() is None

    def stop(self) -> None:
        if self.preparing():
            self.worker.terminate()
            self.worker.wait()
        self.worker = None

    def loading(self) -> dict | None:
        if not self.preparing():
            return None
        try:
            return json.loads(self.progress.read_text())
        except (OSError, ValueError):
            return {"done": 0, "total": 0, "kind": "", "level": ""}

    def want(self, level: str | None) -> None:
        """The storey the modeller is looking at: prepared first."""
        if level in self.outline.base and self.preparing():
            self.progress.with_suffix(".want").write_text(level)

    def backdrop(self, stage: str | None, level: str) -> bytes | None:
        png = self.session(stage).backdrop(level, wait=not self.preparing())
        if png is None:
            self.want(level)
        return png

    def session(self, stage: str | None) -> Session:
        if stage == "outline" or (stage is None and self.rooms is None):
            return self.outline
        if self.rooms is None:
            raise ValueError(self.t("b.locked"))
        return self.rooms

    def check_edit(self, stage: str | None) -> None:
        """Nothing is edited while a job runs, nor the outlines once F2.1 is closed."""
        if self.busy():
            raise ValueError(self._busy())
        if self.session(stage) is self.outline and self.closed():
            raise ValueError(self.t("b.closed"))

    def _busy(self) -> str:
        return self.t("b22.busy") if (self.job or {}).get("what") == "close22" else self.t("b.busy")

    def busy(self) -> bool:
        return bool(self.job and self.job["state"] == "running")

    def state(self, stage: str | None) -> dict:
        s = self.session(stage)
        o = [lv for lv in self.outline.levels if not self.outline.s["approved"].get(lv)]
        return {**s.state(), "loading": self.loading(), "stages": {
            "closed": self.closed(), "rooms_open": self.rooms is not None, "missing_proposals": self.missing_proposals(),
            "not_approved": o, "busy": self.busy(), "reopened": self._reopened_file().exists(), "recovered": self.recovered_text(self.t) if self.recovered else None,
            "rooms_left": [lv for lv in self.rooms.levels if not self.rooms.s["approved"].get(lv)] if self.rooms else None,
            "format1": self.lay.v1, "closed22": self.closed22(), "job": (self.job or {}).get("what")}}

    # -- what closing F2.1 would do
    def _blocking(self, sid: str = "2.1") -> list[str]:
        """Gates before `sid` that are not approved (the same condition as `run --from <next>`)."""
        gates = package.read_state(self.lay).get("gates") or {}
        return [SUBPHASES[s]["gate"] for s in ORDER[:ORDER.index(sid)] if SUBPHASES[s]["gate"] not in gates]

    def _outline_of(self, lv: str) -> Polygon:
        return outline_as_approved(self.outline, lv)

    def _frozen_verticals(self, lv: str) -> list[Polygon] | None:
        f = self.b / f"{lv}-verticals.json"
        return [_poly(v["polygon"], v.get("holes")) for v in json.loads(f.read_text())["verticals"]] if f.exists() else None

    def changed(self) -> list[str]:
        """Storeys of F2.2 whose frozen outline (or one of its own plates') or verticals are not those of the F2.1
        session now: they need a new room proposal."""
        summary = json.loads((self.b / "levels.json").read_text())
        out = []
        for lv in self.project.cfg.get("views", {}):
            if lv not in self.outline.levels:
                continue
            diff = not (self.b / f"{lv}-rooms.json").exists()
            for k in [t for t in self.outline.levels if self.outline.base[t] == lv]:
                old = summary["envelopes"].get(k)
                holes = (summary.get("envelope_holes") or {}).get(k, [])
                diff = diff or old is None or not _same(_poly(old, holes), self._outline_of(k))
                frozen = self._frozen_verticals(k)
                now = [room_polygon(z) for z in self.outline.rooms[k] if z["fixed"]]
                diff = diff or frozen is None or len(frozen) != len(now) or not all(any(_same(p, q) for q in now) for p in frozen)
            f = self.b / "board" / "session.json"  # rooms drawn on an older freeze than the last one
            if not diff and f.exists():
                start = json.loads(f.read_text()).get("start_envelopes", {}).get(lv)
                diff = start is None or not _same(_poly(start), _poly(summary["envelopes"][lv]))
            if diff:
                out.append(lv)
        return out

    def table(self) -> list[dict]:
        """The rows of outlines.csv, from the session."""
        A = json.loads((plans_of(self.project.work) / "levels.json").read_text())
        rows = []
        for lv in self.project.cfg.get("levels", []):
            name = lv["name"]
            if name not in self.outline.levels:
                continue
            p, a = self._outline_of(name), round(Polygon(A[name]["outline"]).area, 2)
            own = sum(self._outline_of(k).area for k in self.outline.levels if self.outline.base[k] == name and k != name)
            rows.append({"level": name, "height_m": lv.get("height"), "area_A_m2": a, "area_B_m2": round(p.area, 2),
                         "change": round((p.area + own - a) / a, 4),  # plan A draws the storey with its own plates
                         "verticals": "; ".join(f"{z['name'].split('_', 1)[-1]} {z['area']} m²" for z in self.outline.rooms[name] if z["fixed"])})
        return rows

    def rooms_work(self) -> list[dict]:
        """Per storey, what the rooms session holds (it exists also while F2.1 is open again)."""
        f = self.b / "board" / "session.json"
        if not f.exists():
            return []
        s = json.loads(f.read_text())
        return [{"level": lv, "steps": sum(st["level"] == lv for st in s["steps"]), "approved": bool(s["approved"].get(lv))}
                for lv in s["start"]]

    def problems(self) -> list[str]:
        """What in the geometry keeps phase 3 from closing (`outline_page.problems`), in the language of the page."""
        from bim2osm import outline_page

        return [self.t(k, **v) for k, v in outline_page.problems(self.project, self.outline)]

    def close_preview(self) -> dict:
        changed, work = self.changed(), self.rooms_work()
        lost, total = sum(r["steps"] for r in work if r["level"] in changed), sum(r["steps"] for r in work)
        return {"table": self.table(), "observations": self.outline.accepted(),
                "not_approved": [lv for lv in self.outline.levels if not self.outline.s["approved"].get(lv)],
                "blocking": self._blocking(), "problems": self.problems(), "closed": self.closed(), "model_check": self._counts_now(),
                "rooms": [{**r, "changed": r["level"] in changed} for r in work], "changed": changed,
                # room steps that are set aside; `ask`: all the storeys changed, or more than half of them go
                "loss": {"steps": lost, "total": total, "ask": lost > 0 and (2 * lost > total or all(r["level"] in changed for r in work))}}

    def close22_preview(self) -> dict:
        """What closing F2.2 would do. The programme line (rooms vs the F1.1 programme) is measured by the integration
        itself: the job's result and the F2.2 package say it, not this preview."""
        st = package.read_state(self.lay)
        gate = (st.get("gates") or {}).get("F2.2")
        left = [lv for lv in self.rooms.levels if not self.rooms.s["approved"].get(lv)] if self.rooms else []
        blocking = self._blocking("2.2")
        if not self.closed() and "F2.1" not in blocking:
            blocking.append("F2.1")
        r = self.rooms
        rows = [{"level": lv, "rooms": sum(not z.get("outdoor") for z in r.rooms[lv]), "steps": sum(st["level"] == lv for st in r.s["steps"]),
                 "approved": bool(r.s["approved"].get(lv))} for lv in r.levels] if r else []
        return {"rooms": rows, "observations": r.accepted() if r else {}, "problems": self._room_problems(),
                "not_approved": left, "blocking": blocking, "format1": self.lay.v1, "closed21": self.closed(),
                "closed22": self.closed22(), "approved22": ({"revision": gate.get("revision"), "date": str(gate.get("date"))} if gate else None),
                "target": self.lay.compile_copy.relative_to(self.root).as_posix(), "model_check": self._counts_now(),
                "stale": [phase_label(s, short=True) for s in ORDER[ORDER.index("2.3"):] if SUBPHASES[s]["gate"] in (st.get("gates") or {})]}

    def _room_problems(self) -> list[str]:
        """Rooms of phase 2 that are not drawn, or came together in the proposal: phase 4 does not close with them."""
        from bim2osm.rooms_page import problems

        return [self.t(k, **v) for k, v in problems(self.project, self.rooms)] if self.rooms else []

    def reopen_preview(self) -> dict:
        return {"rooms": self.rooms_work(), "levels": self.outline.levels, "stale": [phase_label(s, short=True) for s in ORDER[ORDER.index("2.1"):]
                                                      if SUBPHASES[s]["gate"] in (package.read_state(self.lay).get("gates") or {})]}

    # -- backups
    def _keep(self, f: Path, why: str) -> Path:
        d = f.parent / "backups"
        d.mkdir(exist_ok=True)
        out = d / f"{datetime.now():%Y%m%d-%H%M%S}-{why}{f.suffix}"
        i = 2
        while out.exists():
            out, i = d / f"{datetime.now():%Y%m%d-%H%M%S}-{why}-{i}{f.suffix}", i + 1
        shutil.copy2(f, out)
        return out

    def _reopened_file(self) -> Path:
        return self.undo.reopened

    def _marker(self) -> Path:
        return self.undo.marker

    def _snapshot(self, what: str = "close") -> Path:
        return self.undo.snapshot(what, "2.2" if what == "close22" else "2.1")

    def _restore(self, d: Path) -> None:
        self.undo.restore(d)

    # -- the 3D preview: computed on demand from a copy of the sessions, in a thread, off the path of the edits
    def _preview_key(self) -> str:
        import hashlib

        src = [s for s in (self.outline, self.rooms) if s is not None]
        return hashlib.sha256(json.dumps([[s.rooms, s.envs, s.plates, [s.air_walls(lv) for lv in s.levels], s.s["approved"], s.s.get("approved_notes")] for s in src],
                                         sort_keys=True).encode()).hexdigest()

    def preview(self) -> dict:
        """{state: computing | ready | failed, key, error, counts}: the preview of the sessions as they are now; `counts`: of
        its model check."""
        src, key, p = [s for s in (self.outline, self.rooms) if s is not None], self._preview_key(), self._preview
        if p and p["state"] == "computing":
            return {"state": "computing", "key": p["key"]}
        if not p or p["key"] != key:
            p = self._preview = {"state": "computing", "key": key, "data": None, "error": None, "counts": None, "ways": {}}
            copies = [_frozen(s) for s in src]
            threading.Thread(target=self._compute_preview, args=(p, copies), daemon=True).start()
        return {k: p[k] for k in ("state", "key", "error", "counts")}

    def _compute_preview(self, p: dict, copies: list) -> None:
        from bim2osm import model_check, preview3d

        keep: dict = {}
        try:
            data = preview3d.build(self.project, *copies, keep=keep)
            p["data"] = data
        except Exception as e:  # noqa: BLE001 (a session half drawn is not an error of the editor)
            p["state"], p["error"] = "failed", f"{type(e).__name__}: {e}"
            return
        try:
            data["check"] = model_check.find(copies[0], copies[1] if len(copies) > 1 else None, data, keep)
            p["counts"] = data["check"]["counts"]
        except Exception as e:  # noqa: BLE001 (it informs: the volumes are shown without it)
            data["check"] = {"error": f"{type(e).__name__}: {e}"}
        p["copies"], p["keep"], data["key"] = copies, keep, p["key"]
        p["state"] = "ready"

    def _counts_now(self) -> dict | None:
        """The counts of the model check, when the preview was computed for the sessions as they are."""
        p = self._preview
        return p["counts"] if p and p["state"] == "ready" and p["key"] == self._preview_key() else None

    def improve(self, entry: int, key: str) -> dict:
        """{state: computing | ready | old, moves, …}: the way to improve one entry of the model check, looked for in a
        thread when the modeller opens it (one at a time: asking for another one, or for -1, stops the last)."""
        p = self._preview
        if not p or p["state"] != "ready" or p["key"] != key:
            return {"state": "old"}
        self._wanted = entry
        if entry < 0 or "entries" not in p["data"].get("check", {}) or entry >= len(p["data"]["check"]["entries"]):
            return {"state": "ready", "moves": []}
        if entry in p["ways"]:
            return p["ways"][entry]
        t = getattr(self, "_improver", None)
        if t is None or not t.is_alive():
            self._improver = threading.Thread(target=self._find_way, args=(p, entry), daemon=True)
            self._improver.start()
        return {"state": "computing"}

    def _find_way(self, p: dict, entry: int) -> None:
        from bim2osm import model_check

        o, r = p["copies"][0], p["copies"][1] if len(p["copies"]) > 1 else None
        try:
            got = model_check.improve(self.project, o, r, p["data"], p["keep"], p["data"]["check"], entry,
                                      stop=lambda: self._wanted != entry or self._preview is not p)
        except Exception as e:  # noqa: BLE001 (no way is proposed)
            got = {"moves": [], "f21": False, "change": {}, "error": f"{type(e).__name__}: {e}"}
        if got is not None:
            p["ways"][entry] = {"state": "ready", **got}

    def preview_page(self) -> str:
        from bim2osm.viewer3d import preview_page

        p = self._preview
        if not p or p["state"] != "ready":
            raise ValueError(self.t("p3.notready"))
        return preview_page(p["data"], self.t, fail_script(self.t))

    # -- jobs
    def _start(self, steps: list[dict], backup: bool = True, what: str = "close") -> None:
        """`what`: close (F2.1, also the room proposals) | close22."""
        if self.busy():
            raise ValueError(self._busy())
        self.job = {"state": "running", "what": what, "started": time.time(), "steps": [{**{k: v for k, v in s.items() if k != "do"}, "state": "pending"}
                                                                                        for s in steps], "error": None, "result": None}
        self.thread = threading.Thread(target=self._work, args=(steps, self.job), daemon=True)
        self.thread.start()

    def _work(self, steps: list[dict], job: dict) -> None:
        from bim2osm.status import record

        t0, d, i = time.time(), None, 0
        try:
            d = self._snapshot(job.get("what", "close"))
            for i, s in enumerate(steps):
                job["steps"][i]["state"] = "running"
                self._same_code()  # finding 36: the code may change while a job runs; the failure puts everything back
                t = time.time()
                out = s["do"]()
                job["steps"][i].update(state="done" if out != "skip" else "skipped", seconds=round(time.time() - t, 1))
                if isinstance(out, str) and out != "skip":
                    with (d / "close.log").open("a", encoding="utf-8") as f:
                        f.write(f"== {s['key']}\n{out}\n")
            self._marker().unlink(missing_ok=True)
            self.prepare()
            job["state"] = "done"
        except BaseException as e:  # noqa: BLE001 (whatever happens, the previous state comes back)
            job["steps"][i]["state"] = "failed"
            msg = str(e) or type(e).__name__
            try:
                if d:
                    (d / "close.log").open("a", encoding="utf-8").write(f"== {steps[i]['key']} FAILED\n{msg}\n")
                    self._restore(d)
                self.outline = Session(self.project, stage="outline")
                self._open_rooms()
                self.prepare()
                job["error"] = msg
            except Exception as e2:  # noqa: BLE001
                job["error"] = f"{msg}\n" + self.t("b.norestore", error=e2, folder=d)
            job["state"] = "failed"
        record(self.root, "close-phase-4" if job.get("what") == "close22" else "close-phase-3", t0, time.time(), exit=0 if job["state"] == "done" else 1,
               steps=[{"step": s["key"], "seconds": s.get("seconds", 0)} for s in job["steps"] if s["state"] in ("done", "failed")])

    def job_state(self) -> dict:
        if not self.job:
            return {"state": "none"}
        return {**self.job, "seconds": round(time.time() - self.job["started"])}

    # -- closing F2.1
    def _same_code(self) -> None:
        """Finding 36: the steps of a job run as commands with the code on disk; when it is not the code this server
        started with, nothing starts (the modeller restarts the editor)."""
        if loaded_version() != code_version():
            raise ValueError(self.t("b.restart"))

    def close(self) -> None:
        self._same_code()
        if self.closed():
            raise ValueError(self.t("b.already"))
        pre = self.close_preview()
        if pre["not_approved"]:
            raise ValueError(self.t("b.left", levels=", ".join(pre["not_approved"])))
        if pre["blocking"]:
            raise ValueError(self.t("b.blocking", gates=", ".join(pre["blocking"])))
        if pre["problems"]:
            raise ValueError(self.t("b.problems", list="; ".join(pre["problems"])))
        changed = set(pre["changed"])
        steps = [{"key": "freeze", "do": self._freeze}, {"key": "schema", "do": self._schema},
                 {"key": "package", "do": self._publish}, {"key": "gate", "do": self._approve},
                 *[{"key": "rooms", "level": lv, "do": lambda lv=lv: self._propose(lv)} for lv in self.project.cfg["views"] if lv in changed],
                 {"key": "session", "do": lambda: self._rooms_session(changed)}]
        self._start(steps)

    def propose(self) -> None:
        """F2.1 was closed outside the page (by the CLI): only the room proposals that are missing."""
        self._same_code()
        if not self.closed():
            raise ValueError(self.t("b.propose"))
        missing = self.missing_proposals()
        self._start([*[{"key": "rooms", "level": lv, "do": lambda lv=lv: self._propose(lv)} for lv in missing],
                     {"key": "session", "do": lambda: self._rooms_session(set(missing))}])

    def _freeze(self) -> str:
        return json.dumps(freeze_as_approved(self.outline), ensure_ascii=False)

    def _schema(self) -> str:
        out, _, bad = schema_as_approved(self.outline, lambda: self.run(["schema", str(self.root)]))
        if bad:
            raise RuntimeError(self.t("b.compiled", levels=", ".join(bad)))
        return out

    def _publish(self) -> str:
        from bim2osm.extract import Project

        rev = package.publish_outlines(Project.load(self.root))
        accepted = self.outline.accepted_records()
        import yaml

        items = [{"id": lv, "action": "approve", **({"accepted": accepted[lv]} if accepted.get(lv) else {})}
                 for lv in self.outline.levels]
        (rev / "feedback.yaml").write_text(
            f"# Phase 3 {rev.name}: closed by the modeller in the editor (Close phase 3)\n" + yaml.safe_dump(
                {"gate": "F2.1", "revision": rev.name, "disposition": "approved", "by": "modeller, in the editor (Close phase 3)",
                 "at": datetime.now().isoformat(timespec="seconds"),
                 "editor_session": f"session.json: {len(self.outline.s['steps'])} steps, every outline approved in the editor",
                 "items": items}, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
        package.manifest(rev, f"{package_name('2.1', self.lay.format)}/{rev.name}")
        return f"{rev.relative_to(self.root)}"

    def _approve(self) -> str:
        redone = "F2.1" in (package.read_state(self.lay).get("gates") or {})
        before = json.loads(self._reopened_file().read_text()).get("stale_before", []) if self._reopened_file().exists() else None
        self._later = (redone, before)
        package.approve(self.root, ["2.1"], via=f"editor: Close phase 3 confirmed by the modeller, {datetime.now():%Y-%m-%d %H:%M}")
        return "approved"

    def _propose(self, lv: str) -> str:
        force = ["--force"] if (self.b / f"{lv}-rooms.dxf").exists() else []
        return self.run(["rooms", str(self.root), "--level", lv, *force])

    def _rooms_session(self, changed: set[str]) -> str:
        """The rooms session on the frozen outlines: new where they changed, as it was where they did not."""
        f = self.b / "board" / "session.json"
        log = "new session"
        if changed:
            from bim2osm.board_server import session_rooms
            from bim2osm.rooms import align_storeys

            kept = session_rooms(self.project, f)[0] if f.exists() and not self.missing_proposals() else {}
            align_storeys(self.project, {lv: r for lv, r in kept.items() if lv not in changed})
        if f.exists() and changed:
            kept = self._keep(f, "before-close-phase-3")
            log = f"session before: {kept.name}; " + self._carry(json.loads(f.read_text()), changed, kept.stem)
        elif f.exists():
            log = "session kept (no outline and no vertical changed)"
        redone, before = getattr(self, "_later", (False, None))
        if not changed and before is not None:  # opened and closed again without a change: nothing later got old
            st = package.read_state(self.lay)
            st["stale"] = [s for s in before if s != "2.1"]
            package.write_state(self.lay, st)
        elif redone:
            package.mark_stale(self.root, "2.2")
        self._reopened_file().unlink(missing_ok=True)
        package.write_readme(self.root)
        self._open_rooms()
        if changed and self.lay.v2:  # what the editor opens with, to read before it
            from bim2osm.extract import Project

            package.publish_rooms_proposal(Project.load(self.root))
        if self.job:
            self.job["result"] = {"changed": sorted(changed), "kept": [lv for lv in self.rooms.levels if lv not in changed],
                                  **getattr(self, "_carried", {})}
        return log

    def _carry(self, old: dict, changed: set[str], tag: str) -> str:
        """The session file after a new freeze. A storey that did not change keeps its rooms (compared polygon by
        polygon) and its steps; a step that cannot be replayed alone (it copied from a storey that changed) stays in
        the list as done: the rooms are stored, undo stops there. A changed storey starts from its new proposal; its
        steps are written as a file for `--apply`."""
        import yaml

        path = self.b / "board" / "session.json"
        kept = [lv for lv in old["start"] if lv not in changed]
        was = replayed(self.project, old)  # {level: rooms}, {level: outline} of the old session
        envs = json.loads((self.b / "levels.json").read_text())["envelopes"]
        new = copy.deepcopy(old)
        new["redo"] = []
        if new.get("start_plates"):
            new["start_plates"] = {k: [[round(x, 4), round(y, 4)] for x, y in envs[k]] for k in new["start_plates"] if k in envs}
        for lv in changed:
            r = json.loads((self.b / f"{lv}-rooms.json").read_text())
            new["start"][lv] = [_rec(z, lv) for z in r.get("rooms_auto", r["rooms"])]
            new["start_envelopes"][lv] = [[round(x, 4), round(y, 4)] for x, y in envs[lv]]
            new["approved"][lv] = False
            (new.get("approved_notes") or {}).pop(lv, None)
            for k in ("rooms", "envs"):
                (new.get("done") or {}).get(k, {}).pop(lv, None)
        steps, lost = [], {}
        for st in new["steps"]:
            if st["level"] in changed:
                lost.setdefault(st["level"], []).append(st)
                continue
            if st.get("links"):
                st["links"] = [ln for ln in st["links"] if ln["level"] not in changed]
            for op in st["ops"]:
                for k in ("levels", "_levels"):
                    if isinstance(op.get(k), list):
                        op[k] = [lv for lv in op[k] if lv not in changed]
            steps.append(st)
        done_old = (new.get("done") or {}).get("steps", 0)
        new_done = sum(1 for st in old["steps"][:done_old] if st["level"] not in changed)
        for i, st in enumerate(steps, 1):
            st["seq"] = i
        new["steps"] = steps
        if new.get("done"):
            new["done"]["steps"] = new_done

        def same() -> bool:
            try:
                now = replayed(self.project, new)
            except Exception:  # noqa: BLE001 (a step that does not stand alone)
                return False
            return all(now[0][lv] == was[0][lv] and now[1][lv] == was[1][lv] for lv in kept)

        undoable = same()
        if not undoable:
            new["done"] = {"steps": len(steps), "rooms": {lv: was[0][lv] for lv in kept}, "envs": {lv: was[1][lv] for lv in kept}}
            if not same():
                raise RuntimeError(self.t("b.notkept", levels=", ".join(kept)))
        files = {}
        for lv, sts in lost.items():
            rows = [{"level": lv, "why": st["why"] or "made before phase 3 was closed again",
                     "ops": [{k: v for k, v in op.items() if not k.startswith("_")} for op in st["ops"]]} for st in sts if st["ops"]]
            if rows:
                f = path.parent / "backups" / f"steps-{lv}-{tag}.yaml"
                f.write_text(yaml.safe_dump({"stage": "rooms", "steps": rows}, sort_keys=False, allow_unicode=True, width=200), encoding="utf-8")
                files[lv] = f.relative_to(self.root).as_posix()
        atomic.write_text(path, json.dumps(new, indent=1, ensure_ascii=False))
        self._carried = {"lost_steps": {lv: len(v) for lv, v in lost.items()}, "step_files": files,
                         "kept_steps": len(steps), "undoable": undoable}
        return (f"{', '.join(sorted(changed))} new proposal; {', '.join(kept) or 'no storey'} kept with {len(steps)} steps"
                + ("" if undoable else " (as done: not undoable)"))

    # -- closing F2.2: what `board --integrate` does in a format 1 project, then gate F2.2
    def close22(self) -> None:
        self._same_code()
        if self.busy():
            raise ValueError(self._busy())
        pre = self.close22_preview()
        if not pre["format1"]:
            raise ValueError(self.t("b22.format0"))
        if pre["blocking"]:
            raise ValueError(self.t("b.blocking", gates=", ".join(pre["blocking"])))
        if self.rooms is None:
            raise ValueError(self.t("b.locked"))
        if pre["not_approved"]:
            raise ValueError(self.t("b.left", levels=", ".join(pre["not_approved"])))
        if pre["problems"]:
            raise ValueError(self.t("b.problems4", list="; ".join(pre["problems"])))
        self._integrated = None
        self._start([{"key": "integrate", "do": self._integrate}, {"key": "package22", "do": self._publish22},
                     {"key": "gate22", "do": self._approve22}], what="close22")

    def _integrate(self) -> str:
        from bim2osm.board_server import integrate, integrate_lines, programme_line

        self._integrated = integrate(Session(self.project), self.lay.compile_copy)  # as `board --integrate`
        if self.job:
            self.job["result"] = {"programme": programme_line(self._integrated), "levels": self._integrated["levels"]}
        return "\n".join(integrate_lines(self._integrated))

    def _publish22(self) -> str:
        import yaml

        from bim2osm.board_server import programme_line
        from bim2osm.extract import Project

        rev = package.publish_rooms(Project.load(self.root), self._integrated, self.lay.compile_copy)
        r, accepted = self._integrated, self.rooms.accepted_records()
        line = programme_line(r)
        st = r.get("strips") or {}
        # as Close F2.1: the record of the gate; it also keeps the programme line (review.md is replaced on approval)
        (rev / "feedback.yaml").write_text(
            f"# Phase 4 {rev.name}: closed by the modeller in the editor (Close phase 4)\n" + yaml.safe_dump(
                {"gate": "F2.2", "revision": rev.name, "disposition": "approved", "by": "modeller, in the editor (Close phase 4)",
                 "at": datetime.now().isoformat(timespec="seconds"),
                 "editor_session": f"session.json: {len(self.rooms.s['steps'])} steps, every storey approved in the editor",
                 "measured": ["rooms per level: " + ", ".join(f"{k} {v}" for k, v in r["levels"].items()),
                              *([line] if line else []),
                              f"strips between storeys closed: {st.get('fixed', 0)}; kept: {len(st.get('kept', []))}"],
                 "items": [{"id": lv, "action": "approve", **({"accepted": accepted[lv]} if accepted.get(lv) else {})}
                           for lv in self.rooms.levels]}, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
        package.manifest(rev, f"{package_name('2.2', self.lay.format)}/{rev.name}")
        if self.job:
            self.job["result"] = {**(self.job["result"] or {}), "package": rev.relative_to(self.root).as_posix(),
                                  "feedback": (rev / "feedback.yaml").relative_to(self.root).as_posix()}
        return f"Phase 4 package -> {rev.relative_to(self.root)}; review -> {(rev.parent.parent / 'review.md').relative_to(self.root)}"

    def _approve22(self) -> str:
        package.approve(self.root, ["2.2"], via=f"editor: Close phase 4 confirmed by the modeller, {datetime.now():%Y-%m-%d %H:%M}")
        package.mark_stale(self.root, "2.3")  # the gates after it were approved on the rooms before
        if self.job:
            self.job["result"] = {**(self.job["result"] or {}), "approved": self.lay.subphase("2.2").relative_to(self.root).as_posix()}
        return "approved"

    # -- back to F2.1
    def reopen(self, levels: list[str] | tuple = ()) -> None:
        """F2.1 open again; `levels`: the storeys to open at once for editing (the others stay approved)."""
        if self.busy():
            raise ValueError(self._busy())
        if not self.closed():
            raise ValueError(self.t("b.notclosed"))
        d = self.undo.snapshot("reopen")
        try:
            self._keep(self.dir / "session.json", "before-reopen")
            if (self.b / "board" / "session.json").exists():
                self._keep(self.b / "board" / "session.json", "before-reopen-phase-3")
            st = package.read_state(self.lay)
            atomic.write_text(self._reopened_file(), json.dumps({"at": datetime.now().isoformat(timespec="seconds"),
                                                                 "stale_before": st.get("stale") or []}))
            now = time.time()  # what is drawn until here is approved work (Session.undo_protected)
            self.outline.s["approved_at"] = {lv: now for lv in self.outline.levels} | (self.outline.s.get("approved_at") or {})
            self.outline.s["approved"] |= {lv: False for lv in levels if lv in self.outline.levels}
            self.outline.save()  # once, with all of them
            package.mark_stale(self.root, "2.1")
            package.write_readme(self.root)
        except Exception as e:
            self.undo.restore(d)
            self.outline = Session(self.project, stage="outline")
            self._open_rooms()
            self.prepare()
            raise ValueError(self.t("b.notreopened", error=e)) from e
        self._marker().unlink(missing_ok=True)  # done: before this, the next start puts everything back
        self.rooms = None
        self.job = None
