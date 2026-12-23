"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");
const {consumeSSEStream} = require("../web/sse.js");

function streamFrom(chunks) {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    }
  });
}

test("parses normal events and finish reason", async () => {
  const text = [];
  const finish = await consumeSSEStream(streamFrom([
    'data: {"choices":[{"delta":{"content":"Hello"} }]}\n\n',
    'data: {"choices":[{"delta":{"content":" world"},"finish_reason":"stop"}]}\n\n',
    'data: [DONE]\n\n'
  ]), value => text.push(value));
  assert.deepEqual(text, ["Hello", " world"]);
  assert.equal(finish, "stop");
});

test("flushes an unterminated final event", async () => {
  const text = [];
  const finish = await consumeSSEStream(streamFrom([
    'data: {"choices":[{"delta":{"content":"tail"},"finish_reason":"stop"}]}'
  ]), value => text.push(value));
  assert.deepEqual(text, ["tail"]);
  assert.equal(finish, "stop");
});

test("handles split UTF-8 characters, CRLF, and multiline data", async () => {
  const bytes = new TextEncoder().encode(
    'data: {"choices":[{"delta":{"content":"salam ə"}},\r\ndata: {"ignored":true}]}\r\n\r\n'
  );
  const splitAt = bytes.indexOf(0xC9) + 1;
  const text = [];
  await consumeSSEStream(new ReadableStream({
    start(controller) {
      controller.enqueue(bytes.slice(0, splitAt));
      controller.enqueue(bytes.slice(splitAt));
      controller.close();
    }
  }), value => text.push(value));
  assert.deepEqual(text, ["salam ə"]);
});

test("surfaces server error events", async () => {
  await assert.rejects(
    consumeSSEStream(streamFrom(['data: {"error":{"message":"bad request"}}']), () => {}),
    /bad request/
  );
});

test("forwards streamed tool-call fragments", async () => {
  const parts = [];
  const finish = await consumeSSEStream(streamFrom([
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"get_weather","arguments":"{\\"city\\""}}]}}]}\n\n',
    'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":":\\"Baku\\"}"}}]},"finish_reason":"tool_calls"}]}\n\n',
    'data: [DONE]\n\n'
  ]), () => {}, part => parts.push(part));
  assert.equal(finish, "tool_calls");
  assert.equal(parts.length, 2);
  assert.equal(parts[0].id, "call_1");
  assert.equal(parts[0].function.name, "get_weather");
  assert.equal(parts[1].function.arguments, ':"Baku"}');
});

test("chat UI script parses and exposes only opt-in tools", () => {
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  const start = html.indexOf("<script>");
  const end = html.lastIndexOf("</script>");
  assert.ok(start >= 0 && end > start, "inline UI script exists");
  assert.doesNotThrow(() => new vm.Script(html.slice(start + 8, end)));
  assert.match(html, /id="tools"/);
  assert.match(html, /get_weather/);
  assert.match(html, /calculate/);
  assert.match(html, /\/tools\/execute/);
  assert.match(html, /toolCount >= 3/);
  assert.match(html, /id="rag"/);
  assert.match(html, /retrieveRagContext/);
  assert.ok(html.includes('fetch("/rag/search"'));
  assert.match(html, /untrusted reference data/);
});
