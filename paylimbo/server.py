"""The dashboard: a web page to choose a shop, switch bugs on, run the tests and replay a failure."""
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .history import History
from .report import make_report, names


def create_dashboard(engines, history: History) -> FastAPI:
    app = FastAPI(title="PayLimbo")
    engines = {e.kind: e for e in engines}
    busy = threading.Lock()                      # one test run at a time
    state = {"done": 0, "total": 0, "running": False, "run_id": None, "error": None}

    @app.get("/api/info")
    def info():
        return {**names(), "shops": [
            {"id": e.kind, "name": e.name, "page": e.wire_url + "/shop/" if e.has_page else None,
             "phone": e.wire_url + "/bank/upi?customer=asha" if e.has_page else None,
             "bugs": [{"id": k, "title": t, "text": d} for k, (t, d) in e.bugs.items()]} for e in engines.values()]}

    def work(engine, bugs, browser, show):
        try:
            result = engine.run_all(bugs, browser=browser, show=show,
                                    progress=lambda done, total: state.update(done=done, total=total))
            state["run_id"] = history.save(result)
        except Exception as problem:             # show it on the page instead of hanging
            state["error"] = f"The test run stopped. {problem}"
        finally:
            state["running"] = False
            busy.release()

    @app.post("/api/run")
    def run(body: dict):
        engine = engines.get(body.get("shop"))
        if engine is None:
            raise HTTPException(400, "Choose a shop to test.")
        bugs = [b for b in engine.bugs if b in body.get("bugs", [])]
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "A test run is already going. Wait for it to finish.")
        state.update(done=0, total=0, running=True, run_id=None, error=None)
        browser = bool(body.get("browser")) and engine.has_page
        threading.Thread(target=work, args=(engine, bugs, browser, bool(body.get("show"))), daemon=True).start()
        return {"started": True}

    @app.get("/api/status")
    def status():
        return state

    @app.get("/api/runs")
    def runs():
        return history.recent()

    def load(run_id):
        result = history.get(run_id)
        if result is None:
            raise HTTPException(404, "That test run is not in the history.")
        return result

    @app.get("/api/runs/{run_id}")
    def one_run(run_id: int):
        return load(run_id)

    @app.get("/api/runs/{run_id}/report")
    def report(run_id: int, download: bool = False):
        headers = {"Content-Disposition": f'attachment; filename="paylimbo-report-{run_id}.html"'} if download else {}
        return HTMLResponse(make_report(load(run_id)), headers=headers)

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "web", html=True))
    return app
