import { connect } from "cloudflare:sockets";

const encoder = new TextEncoder();
const decoder = new TextDecoder();
const MAX_LINE = 64 * 1024;

export function quoteImap(value) {
  if (!/^[\x20-\x7e]*$/.test(value)) throw new Error("Invalid IMAP parameter");
  return '"' + value.replace(/["\\]/g, "\\$&") + '"';
}

export async function withGmailInbox(auth, work) {
  const socket = connect({ hostname: "imap.gmail.com", port: 993 }, { secureTransport: "on" });
  socket.closed.catch(() => {});
  let timer;
  let reader;
  let writer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error("Gmail intake connection timed out")), 25_000);
  });
  const wait = (promise) => Promise.race([promise, deadline]);
  try {
    await wait(socket.opened);
    reader = socket.readable.getReader();
    writer = socket.writable.getWriter();
    let buffer = new Uint8Array();
    let pos = 0;
    let seq = 0;

    async function pull() {
      if (pos < buffer.length) return;
      const chunk = await wait(reader.read());
      if (chunk.done) throw new Error("Gmail IMAP connection closed");
      buffer = chunk.value;
      pos = 0;
    }

    async function readLine() {
      let value = "";
      let bytes = 0;
      for (;;) {
        await pull();
        const newline = buffer.indexOf(10, pos);
        const end = newline >= 0 ? newline : buffer.length;
        bytes += end - pos;
        if (bytes > MAX_LINE) throw new Error("Gmail response line exceeded the limit");
        value += decoder.decode(buffer.subarray(pos, end));
        pos = newline >= 0 ? end + 1 : end;
        if (newline >= 0) return value.endsWith("\r") ? value.slice(0, -1) : value;
      }
    }

    async function readLiteral(length) {
      const value = new Uint8Array(length);
      let at = 0;
      while (at < length) {
        await pull();
        const size = Math.min(length - at, buffer.length - pos);
        value.set(buffer.subarray(pos, pos + size), at);
        pos += size;
        at += size;
      }
      return value;
    }

    async function command(call, maxLiteral = 0) {
      const tag = "K" + ++seq;
      await wait(writer.write(encoder.encode(tag + " " + call + "\r\n")));
      const lines = [];
      let literal = null;
      // A command's unsolicited lines are bounded before accepting a literal.
      while (lines.length < 240) {
        const line = await readLine();
        if (line.startsWith(tag + " ")) return { ok: line.startsWith(tag + " OK"), lines, literal };
        if (/^\* BYE\b/i.test(line)) throw new Error("Gmail closed the session");
        lines.push(line);
        const size = line.match(/\{(\d+)\}$/)?.[1];
        if (size === undefined) continue;
        if (literal || Number(size) > maxLiteral) throw new Error("Gmail literal exceeded the allowed size");
        literal = await readLiteral(Number(size));
      }
      throw new Error("Gmail returned too many lines");
    }

    if (!(await readLine()).startsWith("* OK")) throw new Error("Gmail IMAP did not greet the client");
    const login = await command("LOGIN " + quoteImap(auth.username) + " " + quoteImap(auth.password));
    if (!login.ok) throw new Error("Gmail rejected IMAP authentication");
    return await work(command);
  } finally {
    clearTimeout(timer);
    reader?.releaseLock();
    writer?.releaseLock();
    await socket.close().catch(() => {});
  }
}
