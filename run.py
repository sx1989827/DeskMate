"""Start DeskMate with one command.

    uv run run.py          # development: agent + voice + Vite dev server (hot reload), open http://localhost:5173
    uv run run.py --prod   # one port: builds the page if needed, voice serves it, open http://localhost:5002

Ctrl+C stops everything. If one process exits, the others are stopped too.
"""
import argparse
import asyncio
import os
import shutil
import signal
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
AGENT_PORT = 5001
COLORS = {"agent": "\033[36m", "voice": "\033[35m", "web": "\033[32m", "run": "\033[33m"}
RESET = "\033[0m"


def log(name: str, line: str) -> None:
    color = COLORS.get(name, "") if sys.stdout.isatty() else ""
    end = RESET if color else ""
    print(f"{color}[{name:<5}]{end} {line}", flush=True)


async def pipe(name: str, stream: asyncio.StreamReader) -> None:
    while line := await stream.readline():
        log(name, line.decode(errors="replace").rstrip())


async def start(name: str, *cmd: str, env: dict[str, str] | None = None, cwd: Path = ROOT):
    log("run", f"starting {name}: {' '.join(cmd)}")
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=cwd, env={**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        start_new_session=True)   # own process group, so stopping it also stops npm's children
    asyncio.create_task(pipe(name, proc.stdout))
    return proc


async def run_once(name: str, *cmd: str, cwd: Path = ROOT) -> None:
    proc = await start(name, *cmd, cwd=cwd)
    if await proc.wait() != 0:
        raise SystemExit(f"{name} failed")


async def wait_for_port(port: int, timeout: float = 120) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            await asyncio.sleep(0.5)
    return False


def web_is_stale() -> bool:
    index = WEB / "dist" / "index.html"
    if not index.exists():
        return True
    built = index.stat().st_mtime
    sources = [p for p in (WEB / "src").rglob("*") if p.is_file()] + [WEB / "index.html", WEB / "package.json"]
    return any(p.stat().st_mtime > built for p in sources if p.exists())


async def stop(procs: list) -> None:
    for p in procs:
        if p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    for p in procs:
        try:
            await asyncio.wait_for(p.wait(), 5)
        except asyncio.TimeoutError:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


async def main(prod: bool) -> int:
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("npm is not installed; it is needed for the web page and the MCP filesystem server")
    if not (WEB / "node_modules").exists():
        await run_once("web", npm, "install", "--no-audit", "--no-fund", cwd=WEB)
    if prod and web_is_stale():
        await run_once("web", npm, "run", "build", cwd=WEB)

    procs = []
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopping.set)
    try:
        procs.append(await start("agent", sys.executable, "run_agent.py"))
        if not await wait_for_port(AGENT_PORT):
            log("run", f"agent did not open port {AGENT_PORT}; starting voice anyway (it keeps retrying)")
        voice_env = {"DESKMATE_SERVE_WEB": "1"} if prod else {}
        procs.append(await start("voice", sys.executable, "run_voice.py", env=voice_env))
        if prod:
            log("run", "open http://localhost:5002")
        else:
            procs.append(await start("web", npm, "run", "dev", cwd=WEB))
            log("run", "open http://localhost:5173")

        waits = [asyncio.create_task(p.wait()) for p in procs]
        stop_wait = asyncio.create_task(stopping.wait())
        done, _ = await asyncio.wait([*waits, stop_wait], return_when=asyncio.FIRST_COMPLETED)
        if stop_wait not in done:
            for p, name in zip(procs, ["agent", "voice", "web"]):
                if p.returncode is not None:
                    log("run", f"{name} exited with code {p.returncode}; stopping the others")
        stop_wait.cancel()
        for w in waits:
            w.cancel()
    finally:
        log("run", "stopping")
        await stop(procs)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Start DeskMate (agent, voice and web page).")
    parser.add_argument("--prod", action="store_true",
                        help="build the page and serve it from the voice server on port 5002")
    sys.exit(asyncio.run(main(parser.parse_args().prod)))
