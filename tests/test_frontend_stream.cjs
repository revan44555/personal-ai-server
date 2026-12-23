"use strict";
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
