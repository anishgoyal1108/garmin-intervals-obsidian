#!/usr/bin/env python3
"""A stand-in for the garmin-connect MCP server: answers initialize, then one tools/call with $FAKE_MCP_REPLY."""
import json
import os
import sys

for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-03-26", "capabilities": {}}}), flush=True)
    elif msg.get("method") == "tools/call":
        if os.environ.get("FAKE_MCP_ERROR"):
            result = {"isError": True, "content": [{"type": "text", "text": os.environ["FAKE_MCP_ERROR"]}]}
        else:
            result = {"content": [{"type": "text", "text": open(os.environ["FAKE_MCP_REPLY"], encoding="utf-8").read()}]}
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
