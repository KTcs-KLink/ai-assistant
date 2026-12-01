import { connect } from "cloudflare:sockets";

const encoder = new TextEncoder();

function base64(value) {
  const bytes = encoder.encode(value);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function subjectHeader(subject) {
  const parts = [];
  let chunk = "";
  let bytes = 0;
  for (const letter of subject) {
    const width = encoder.encode(letter).length;
    if (bytes + width > 42) {
      parts.push("=?UTF-8?B?" + base64(chunk) + "?=");
      chunk = "";
      bytes = 0;
    }
    chunk += letter;
    bytes += width;
  }
  if (chunk) parts.push("=?UTF-8?B?" + base64(chunk) + "?=");
  return parts.join("\r\n ");
}

function message(sender, item, messageId) {
  return [
    "From: " + sender,
    "To: " + item.recipient,
    "Subject: " + subjectHeader(item.subject),
    "Date: " + new Date().toUTCString().replace("GMT", "+0000"),
    "Message-ID: " + messageId,
    "MIME-Version: 1.0",
    "Content-Type: text/plain; charset=UTF-8",
    "Content-Transfer-Encoding: base64",
    "",
    (base64(item.body).match(/.{1,76}/g) ?? []).join("\r\n"),
    ".",
    "",
  ].join("\r\n");
}

async function connection(auth, item) {
  let socket;
  let reader;
  let writer;
  let timeout;
  let dataStarted = false;
  let messageId;
  try {
    socket = connect({ hostname: "smtp.gmail.com", port: 465 }, { secureTransport: "on" });
    socket.closed.catch(() => {});
    const deadline = new Promise((_, reject) => {
      timeout = setTimeout(() => reject(new Error("SMTP connection timed out")), 12_000);
    });
    await Promise.race([socket.opened, deadline]);
    reader = socket.readable.getReader();
    writer = socket.writable.getWriter();
    const decoder = new TextDecoder();
    let buffer = "";
    async function reply() {
      let lines = 0;
      while (lines < 48) {
        const end = buffer.indexOf("\r\n");
        if (end < 0) {
          const chunk = await Promise.race([reader.read(), deadline]);
          if (chunk.done) throw new Error("SMTP reply ended");
          buffer += decoder.decode(chunk.value, { stream: true });
          if (buffer.length > 32_768) throw new Error("SMTP reply too long");
          continue;
        }
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        lines += 1;
        if (!/^\d{3}[- ]/.test(line)) throw new Error("Invalid SMTP reply");
        if (line[3] === " ") return Number(line.slice(0, 3));
      }
      throw new Error("SMTP reply exceeded line limit");
    }
    async function command(line) {
      await Promise.race([writer.write(encoder.encode(line + "\r\n")), deadline]);
      return reply();
    }
    if (await reply() !== 220 || await command("EHLO klink-hr-demo") !== 250) return { status: "failed" };
    const identity = btoa("\u0000" + auth.sender + "\u0000" + auth.password);
    let login = await command("AUTH PLAIN " + identity);
    if (login === 334) login = await command(identity);
    if (login !== 235) return { status: "failed" };
    if (!item) return { status: "authenticated" };
    const senderStatus = await command("MAIL FROM:<" + auth.sender + ">");
    if (senderStatus !== 250) return { status: "failed" };
    const recipientStatus = await command("RCPT TO:<" + item.recipient + ">");
    if (recipientStatus !== 250 && recipientStatus !== 251) return { status: "failed" };
    if (await command("DATA") !== 354) return { status: "failed" };
    messageId = "<" + item.id + "@" + auth.sender.split("@")[1] + ">";
    dataStarted = true;
    await Promise.race([writer.write(encoder.encode(message(auth.sender, item, messageId))), deadline]);
    const result = await reply();
    return result === 250 ? { status: "sent", messageId } : { status: result >= 400 ? "failed" : "uncertain", messageId };
  } catch {
    return { status: dataStarted ? "uncertain" : "failed", messageId };
  } finally {
    clearTimeout(timeout);
    reader?.releaseLock();
    writer?.releaseLock();
    if (socket) await socket.close().catch(() => {});
  }
}

export async function gmailProbe(auth) {
  return (await connection(auth, null)).status === "authenticated";
}

export async function deliverApproved(auth, item) {
  return connection(auth, item);
}
