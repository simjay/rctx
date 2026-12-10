import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rctx.model import new_id
from rctx.storage import git


class InterfaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, "RCTX_HOME": str(self.root / "client")}
        repo = self.root / "remote.git"
        git("init", "--bare", "--template=", str(repo))
        self.cli("remote", "add", "example", str(repo), "--allow-write")
        self.cli("init", "example")
        self.cli("namespace", "create", "example/notes")

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "rctx", "--json", *args],
            env=self.env,
            capture_output=True,
            timeout=45,
            check=False,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_parallel_cli_shared_cache_and_scoped_search(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(
                    lambda n: self.cli("remember", "example/notes", n),
                    ["first shared", "second shared"],
                )
            )
        self.assertEqual(len(self.cli("search", "shared")["hits"]), 2)
        hit = results[0]["results"][0]
        self.cli("forget", hit["address"], "--if-revision", hit["revision"], code=2)
        self.cli("forget", hit["address"], "--if-revision", hit["revision"], "--yes")
        self.assertEqual(
            len(self.cli("search", "shared", "--namespace", "example/notes")["hits"]), 1
        )

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "install .[mcp] for stdio integration")
    def test_agent_remember_recall_and_read_only_policy(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def interact(write):
            args = ["-m", "rctx", "mcp", "serve"]
            if write:
                args.append("--allow-write")
            params = StdioServerParameters(command=sys.executable, args=args, env=self.env)
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                listed = {tool.name for tool in (await session.list_tools()).tools}
                self.assertEqual("rctx_remember" in listed, write)

                async def call(name, **kwargs):
                    reply = await session.call_tool(name, kwargs)
                    self.assertFalse(reply.isError, reply.content)
                    data = json.loads(reply.content[0].text)
                    self.assertTrue(data["ok"], data)
                    return data

                if write:
                    await call(
                        "rctx_remember",
                        namespace="example/notes",
                        body="Release every Friday",
                        transaction_id=new_id(),
                    )
                results = await call("rctx_search", query="Friday")
                hit = results["hits"][0]
                item = await call("rctx_get", address=hit["address"], snapshot=hit["snapshot"])
                self.assertEqual(item["body"], "Release every Friday")

        asyncio.run(interact(True))
        asyncio.run(interact(False))
