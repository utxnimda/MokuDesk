'use strict';

// Cordis entry for the pinned DSH runtime. This profile mounts only its LLM
// service and API-key adapter. ctx.llm.stream makes one provider attempt.
exports.inject = ['llm'];
exports.apply = (ctx) => {
  // Let Cordis finish mounting the provider before consuming the one request.
  setImmediate(async () => {
    try {
      let input = '';
      process.stdin.setEncoding('utf8');
      for await (const part of process.stdin) input += part;
      const { model, messages } = JSON.parse(input);
      const stream = ctx.llm.stream({
        provider: 'deepseek-official',
        model,
        messages: messages.map(messageForDsh),
        maxTokens: 8192,
      });
      let receivedBytes = 0;
      for await (const chunk of stream) {
        receivedBytes += Buffer.byteLength(JSON.stringify(chunk));
        if (receivedBytes > 2 * 1024 * 1024) return finish('limit');
        switch (chunk.type) {
          case 'block-start':
            if (!['text', 'reasoning'].includes(chunk.blockType)) return finish('non-text');
            break;
          case 'text-delta':
            process.stdout.write(JSON.stringify({ delta: chunk.text }) + '\n');
            break;
          case 'finish': {
            const { kind, failure } = chunk.reason;
            return finish(kind, failure?.code, failure?.status);
          }
        }
      }
      finish('incomplete');
    } catch {
      finish('error');
    }
  });
};

function messageForDsh({ role, content }, index) {
  // Partner history stores portable text, without adapter-specific replay
  // state. Its original model may differ from the one selected for this turn.
  const source = role === 'assistant'
    ? { kind: 'model', provider: 'partner-history', model: 'unknown' }
    : { kind: role === 'system' ? 'system-prompt' : 'user' };
  return { id: String(index), role, source, content: [{ type: 'text', text: content }] };
}

function finish(reason, code, status) {
  // Provider diagnostics can contain prompts or credentials. Only machine
  // codes and a numeric HTTP status may cross the worker protocol.
  const event = { reason };
  if (typeof code === 'string' && /^[A-Z0-9_]{1,64}$/.test(code)) event.code = code;
  if (Number.isInteger(status) && status >= 100 && status <= 599) event.status = status;
  process.stdout.write(JSON.stringify(event) + '\n', () => process.exit(0));
}
