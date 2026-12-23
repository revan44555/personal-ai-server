"use strict";

/*
 * Minimal SSE consumer for OpenAI-compatible chat completion streams.
 * Handles UTF-8 boundaries, CRLF, multi-line data fields, and a final event
 * that is not followed by a blank line.
 */
async function consumeSSEStream(stream, onText, onToolCall = () => {}) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let dataLines = [];
  let finish = null;

  function dispatch() {
    if (!dataLines.length) return;
    const data = dataLines.join("\n");
    dataLines = [];
    if (data === "[DONE]") return;
    const json = JSON.parse(data);
    if (json.error) throw new Error(json.error.message || "Server xətası");
    const choice = json.choices?.[0];
    if (choice?.delta?.content) onText(choice.delta.content);
    for (const call of choice?.delta?.tool_calls || []) onToolCall(call);
    if (choice?.finish_reason) finish = choice.finish_reason;
  }

  function consumeLines(final = false) {
    // SSE permits CRLF, LF, and CR line endings. Keep a trailing CR buffered
    // until the next chunk so a CRLF split across chunks remains one delimiter.
    let normalized = buffer.replace(/\r\n/g, "\n");
    normalized = final ? normalized.replace(/\r/g, "\n") : normalized.replace(/\r(?!$)/g, "\n");
    const lines = normalized.split("\n");
    buffer = final ? "" : lines.pop();
    for (const line of lines) {
      if (line === "") dispatch();
      else if (line.startsWith("data:")) {
        let value = line.slice(5);
        if (value.startsWith(" ")) value = value.slice(1);
        dataLines.push(value);
      }
      // Ignore comments and non-data SSE fields.
    }
    if (final) {
      if (buffer) {
        if (buffer.startsWith("data:")) {
          let value = buffer.slice(5);
          if (value.startsWith(" ")) value = value.slice(1);
          dataLines.push(value);
        }
        buffer = "";
      }
      dispatch();
    }
  }

  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, {stream: true});
      consumeLines();
    }
    buffer += decoder.decode();
    consumeLines(true);
    return finish;
  } catch (error) {
    try { await reader.cancel(error); } catch {}
    throw error;
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {consumeSSEStream};
} else if (typeof window !== "undefined") {
  window.consumeSSEStream = consumeSSEStream;
}
