"""Disposable loopback journey. Requires Firebase auth emulator and migrated test DB."""
import asyncio
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:18081/api/v1"
AUTH = "http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/accounts:signUp?key=demo"
SCOPE = b"""Project: Invoice Portal
The customer shall sign in.
An administrator shall issue invoices.
The user shall export invoices as PDF.
The administrator shall approve payments.
The system shall track pending payments.
"""


async def exercise():
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        for _ in range(90):
            try:
                if (await client.get(BASE + "/ready")).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            await asyncio.sleep(1)
        else:
            raise RuntimeError("Local server did not report ready")

        async def register():
            response = await client.post(AUTH, json={"returnSecureToken": True})
            response.raise_for_status()
            return {"Authorization": "Bearer " + response.json()["idToken"]}

        user = await register()

        async def request(method, path, **kwargs):
            start = time.perf_counter()
            response = await client.request(method, BASE + path, headers=user, **kwargs)
            print(path.split("/")[-1], response.status_code, round(1000 * (time.perf_counter() - start)), "ms")
            if response.status_code >= 400:
                raise RuntimeError(f"Local request failed with HTTP {response.status_code}")
            return response

        await request("POST", "/auth/firebase")
        params = {"project_name": "Local smoke", "size_fp": 1000, "request_id": str(uuid4())}
        result = (await request("POST", "/estimates/manual", json=params)).json()
        assert result["outputs"]["capacity"]["shortfall_hours"] == 2778.8
        path = "/estimates/" + result["estimate_id"]
        assert (await request("GET", path)).json() == result
        assert (await request("GET", path + "/export/pdf")).content.startswith(b"%PDF")
        assert (await request("GET", path + "/export/json")).json()["outputs_json"] == result["outputs"]
        doc = (await request("POST", "/documents/upload-file", files={
            "file": ("scope.md", SCOPE, "text/markdown")
        })).json()
        doc_path = "/documents/" + doc["id"]
        await request("POST", doc_path + "/extract")
        await request("POST", "/estimates/analyze", json={
            "document_id": doc["id"], "size_fp": 100, "size_source": "user", "reviewed": True
        })
        await request("DELETE", doc_path)
        await request("GET", "/dashboard")
        await request("DELETE", path)

        if "--load" not in sys.argv:
            return
        users = [await register() for _ in range(100)]

        async def timed(headers):
            start = time.perf_counter()
            try:
                response = await client.get(BASE + "/estimates", headers=headers)
                status = str(response.status_code)
            except httpx.TransportError:
                status = "transport_error"
            return (time.perf_counter() - start) * 1000, status

        start = time.perf_counter()
        results = await asyncio.gather(*(timed(headers) for headers in users))
        elapsed = time.perf_counter() - start
        counts = Counter(status for _, status in results)
        print(json.dumps({"operation": "GET /estimates", "concurrency": len(users),
                          "p95_ms": sorted(ms for ms, _ in results)[94],
                          "seconds": elapsed, "requests_per_second": len(users) / elapsed,
                          "statuses": counts}))
        if counts["200"] != 100:
            raise RuntimeError("Load check had unsuccessful requests")


async def main():
    dsn = os.environ.get("PREDICTIQ_TEST_DATABASE_URL", "")
    parsed = urlsplit(dsn)
    if parsed.hostname != "127.0.0.1" or parsed.path != "/predictiq_test":
        raise RuntimeError("Set PREDICTIQ_TEST_DATABASE_URL to disposable loopback predictiq_test")
    if os.getenv("FIREBASE_AUTH_EMULATOR_HOST") != "127.0.0.1:9099":
        raise RuntimeError("Requires the local auth emulator")
    env = {**os.environ, "DATABASE_URL": dsn, "GCLOUD_PROJECT": "demo-predictiq",
           "APP_ENV": "test", "FIREBASE_CREDENTIALS_JSON": "", "FIREBASE_CREDENTIALS_PATH": "missing",
           "STORAGE_BACKEND": "local", "LOCAL_STORAGE_PATH": str(ROOT / ".tools" / "test-uploads"),
           "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "backend")])}
    server = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "18081",
        "--no-access-log", cwd=ROOT, env=env, stdout=asyncio.subprocess.DEVNULL,
    )
    try:
        await exercise()
    finally:
        if server.returncode is None:
            server.terminate()
        await server.wait()


if __name__ == "__main__":
    asyncio.run(main())
