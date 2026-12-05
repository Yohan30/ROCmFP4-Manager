/* Onglet Chat : conversation en streaming + trace des appels d'outils. */

const logEl = document.getElementById("chat-log");
const inputEl = document.getElementById("chat-input");
const sendBtn = document.getElementById("chat-send");
const statusEl = document.getElementById("chat-status");

let history = [];        // messages envoyés au backend
let busy = false;

const bubble = (role, text = "") => {
  const node = document.createElement("div");
  node.className = `msg msg-${role}`;
  const body = document.createElement("div");
  body.className = "msg-body";
  body.textContent = text;
  node.appendChild(body);
  logEl.appendChild(node);
  logEl.scrollTop = logEl.scrollHeight;
  return body;
};

const note = (kind, text) => {
  const node = document.createElement("div");
  node.className = `tool-line tool-${kind}`;
  node.textContent = text;
  logEl.appendChild(node);
  logEl.scrollTop = logEl.scrollHeight;
};

const setBusy = (value) => {
  busy = value;
  sendBtn.disabled = value;
  sendBtn.textContent = value ? "…" : "Envoyer";
};

/* Lecture d'un flux SSE par POST (EventSource ne sait pas poster). */
const streamChat = async (payload, handlers) => {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || response.statusText);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let split;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      const eventLine = block.split("\n").find((l) => l.startsWith("event:"));
      const dataLines = block.split("\n")
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).trimStart());
      if (!eventLine) continue;
      const event = eventLine.slice(7).trim();
      const raw = dataLines.join("\n");
      if (handlers[event]) handlers[event](raw);
    }
  }
};

const ask = async () => {
  if (busy || !window.CHAT_READY) return;
  const question = inputEl.value.trim();
  if (!question) return;

  inputEl.value = "";
  bubble("user", question);
  history.push({ role: "user", content: question });

  const answer = bubble("assistant");
  let answerText = "";
  setBusy(true);
  if (statusEl) statusEl.textContent = "Réflexion…";

  try {
    await streamChat({ instance: window.CHAT_INSTANCE, messages: history }, {
      token: (data) => {
        answerText += JSON.parse(data);
        answer.textContent = answerText;
        logEl.scrollTop = logEl.scrollHeight;
      },
      tool_call: (data) => {
        const call = JSON.parse(data);
        const args = Object.entries(call.arguments || {})
          .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
          .join(", ");
        note("call", `🔧 ${call.name}(${args})`);
        if (statusEl) statusEl.textContent = `Outil : ${call.name}…`;
      },
      tool_result: (data) => {
        const result = JSON.parse(data);
        const short = (result.result || "").split("\n").slice(0, 6).join("\n");
        note("result", short + ((result.result || "").split("\n").length > 6 ? "\n…" : ""));
      },
      notice: (data) => note("notice", JSON.parse(data)),
      error: (data) => note("error", `Erreur : ${JSON.parse(data)}`),
      done: () => {},
    });
    if (answerText.trim()) {
      history.push({ role: "assistant", content: answerText });
    } else {
      answer.textContent = "(pas de réponse)";
    }
  } catch (error) {
    note("error", `Erreur : ${error.message}`);
  } finally {
    setBusy(false);
    if (statusEl) statusEl.textContent = "";
  }
};

if (sendBtn) {
  sendBtn.addEventListener("click", ask);
  inputEl.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      ask();
    }
  });
  const resetBtn = document.getElementById("chat-reset");
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      history = [];
      logEl.innerHTML = "";
      if (statusEl) statusEl.textContent = "";
    });
  }
}
