"""Offline regression tests with a temporary workspace and simulated providers."""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import httpx

workspace = tempfile.TemporaryDirectory()
with patch.dict(os.environ, {"LOCAL_NOTEBOOK_WORKSPACE":workspace.name, "NOTEBOOK_DESKTOP":"0"}):
    import app
import providers

INFO = ("openai/test", {}, False)


class AppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app),base_url="http://127.0.0.1:8000")
        self.addAsyncCleanup(self.client.aclose)
        self.nid = (await self.client.post("/api/notebooks",json={"name":self.id()})).json()["id"]
        self.path = f"/api/notebooks/{self.nid}"
        self.payload = {"question":"calibration"}
        with patch.object(app, "all_models",return_value=[]):
            app.ingest(self.nid, "paper.txt", ("Calibration at the café. " * 10).encode())

    async def test_local_only(self):
        for headers in [{"Host":"unexpected.invalid"},{"Origin":"https://unexpected.invalid"},
                        {"Origin":"null"},{"Sec-Fetch-Site":"cross-site"}]:
            r = await self.client.post(self.path+"/sources",files={"file":("test.txt",b"example")},headers=headers)
            self.assertEqual(r.status_code,403)
        r = await self.client.post(self.path+"/passages",json={"phrase":"CAFE"},headers={"Origin":"http://127.0.0.1:8000"})
        self.assertEqual("café",r.json()["hits"][0]["phrase"])

    async def test_history(self):
        url = self.path+"/history"
        for body in [[{"role":"user","text":"old message"}],[]]:
            self.assertEqual((await self.client.put(url,json=body)).status_code,200)
            self.assertEqual((await self.client.get(url)).json(),body or None)
        await self.client.delete(self.path)
        self.assertEqual((await self.client.put(url,json=[])).status_code,404)

    async def test_embedding_failure(self):
        with patch.object(app.search,"enabled",True), patch.object(app.search,"status","Ready"), \
             patch.object(app.search,"embed",side_effect=OSError("offline")),patch.object(app,"llm",return_value="OK") as reply:
            r = await self.client.post(self.path+"/chat",json={**self.payload,"history":[{"role":"assistant","content":"stray"}]})
            self.assertIn("café",r.json()["citations"][0]["snippet"])
            self.assertEqual([m["role"] for m in reply.call_args.args[0]],["system","user"])
            self.assertIn("keywords",app.search.status)

    async def test_source_response(self):
        model = Mock()
        with patch.dict(sys.modules,{"litellm":model}),patch.dict(os.environ,{"NOTEBOOK_DESKTOP":"0"}):
            model.completion.return_value={"choices":[{"message":{}}]}
            with self.assertRaises(app.HTTPException):
                app.llm([],info=INFO)
            model.completion.return_value={"choices":[{"message":{"content":"partial"},"finish_reason":"length"}]}
            self.assertIn("cut short",app.llm([],info=INFO))

    async def test_protocols(self):
        cases = [
            ("anthropic", {"delta":{"text":"sample"}}),
            ("ollama", {"message":{"content":"sample"}}),
            ("openai", {"choices":[{"delta":{"content":"sample"}}]}),
        ]
        for provider, event in cases:
            self.assertEqual(providers.delta(event,provider)[0],"sample")

    async def test_stream(self):
        async def chunks(*args):
            yield "Hello",None
            yield " world","stop"
        with patch.object(providers,"events",chunks),patch.object(app,"model_info",return_value=INFO):
            r=await self.client.post(self.path+"/chat/stream",json=self.payload)
            items=[json.loads(line) for line in r.text.splitlines()]
            self.assertEqual("".join(i.get("delta","") for i in items),"Hello world")
            self.assertTrue(items[-1]["done"])

    async def test_stop(self):
        closed = asyncio.Event()
        async def chunks(*args):
            try:
                yield "started",None
                await asyncio.sleep(30)
            finally:
                closed.set()
        with patch.object(providers,"events",chunks):
            stream=app.model_events(INFO,[],100)
            self.assertEqual((await anext(stream))["delta"],"started")
            task=asyncio.create_task(anext(stream))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(closed.is_set())

    async def test_writing(self):
        with patch.object(app,"model_info",return_value=INFO),patch.object(app,"CLOUD_CONTEXT_CHARS",100):
            body={"kind":"summary"}
            self.assertGreater((await self.client.post(self.path+"/estimate",json=body)).json()["calls"],1)
            self.assertEqual((await self.client.post(self.path+"/generate",json=body)).status_code,409)
            with patch.object(app,"CLOUD_CONTEXT_CHARS",20):
                self.assertEqual((await self.client.post(self.path+"/estimate",json=body)).status_code,413)
            attempts=[]
            async def transient(*args):
                attempts.append(1)
                if len(attempts)==1:
                    raise httpx.HTTPStatusError("limit",request=None,response=httpx.Response(429))
                yield "OK","stop"
            with patch.object(providers,"events",transient),patch.object(app.asyncio,"sleep"):
                r=await self.client.post(self.path+"/generate?stream=true",json={**body,"confirmed":True})
                self.assertIn("Retrying",r.text)
                self.assertIn('"done":true',r.text)

    async def test_no_import_ai_by_default(self):
        with patch.object(app,"load_settings",return_value={"connections":[{"models":["paid"]}]}), patch.object(app,"llm") as llm:
            app.get_metadata("sample.pdf",[(1,"Example document without DOI")])
            llm.assert_not_called()
        with patch.object(app,"load_settings",return_value={"import_model":"abc::test"}), patch.object(app,"llm",return_value="{}") as llm:
            app.llm_metadata("Sample")
            self.assertEqual(llm.call_args.kwargs["model"],"abc::test")

    async def test_quota(self):
        with patch.object(app.httpx,"get") as get:
            get.return_value.json.return_value={"data":{"free_model_daily_requests":{"remaining":4,"limit":50}}}
            result=app.quota(app.ProbeBody(provider="openrouter",api_key="test"))
            self.assertEqual(result,{"remaining":4,"limit":50})

    async def test_backup(self):
        async def limited(info,*args):
            if info == INFO:
                raise httpx.HTTPStatusError("limit",request=None,response=httpx.Response(429,headers={"Retry-After":"17"}))
            yield "OK","stop"
        for name in ["openrouter/openrouter/free","openrouter/paid"]:
            with patch.object(app,"load_settings",return_value={"backup":"id"}), patch.object(app,"model_info",return_value=(name,{},False)),patch.object(providers,"events",limited):
                lines = "".join([x async for x in app.as_lines(app.model_events(INFO,[],10))])
                self.assertIn("OK" if name.endswith("/free") else "17 seconds",lines)
