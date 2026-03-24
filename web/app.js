const API_BASE_URL = window.API_BASE_URL || "http://localhost:8000";

const chatEl = document.getElementById("chat");
const formEl = document.getElementById("chat-form");
const inputEl = document.getElementById("message");
const providerEl = document.getElementById("provider");
const modelEl = document.getElementById("model");
const modelControlEl = document.getElementById("model-control");
const composerErrorEl = document.getElementById("composer-error");
const SESSION_ID = window.localStorage.getItem("chatbot_session_id") || `web-${Date.now()}`;

window.localStorage.setItem("chatbot_session_id", SESSION_ID);

let providerMetadata = {
  default_provider: "local",
  providers: ["local", "huggingface"],
  huggingface_models: []
};

function addMessage(text, role) {
  const msgEl = document.createElement("div");
  msgEl.className = `msg ${role}`;
  msgEl.textContent = text;
  chatEl.appendChild(msgEl);

  chatEl.scrollTop = chatEl.scrollHeight;
}

function setComposerError(message = "") {
  composerErrorEl.textContent = message;
}

function clearModelOptions(models) {
  modelEl.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "Selecciona un modelo";
  modelEl.appendChild(placeholder);

  models.forEach((model) => {
    const option = document.createElement("option");
    option.value = model;
    option.textContent = model;
    modelEl.appendChild(option);
  });
}

function syncProviderUI() {
  const selectedProvider = providerEl.value || "local";
  const useHf = selectedProvider === "huggingface";
  const hasHfModels = (providerMetadata.huggingface_models || []).length > 0;
  modelControlEl.classList.toggle("hidden", !useHf);
  modelEl.disabled = !useHf || !hasHfModels;
  if (!useHf) {
    modelEl.value = "";
    setComposerError();
    return;
  }

  if (!hasHfModels) {
    setComposerError("No hay modelos de Hugging Face configurados en backend.");
    return;
  }

  setComposerError();
}

function normalizeErrorPayload(detail, status) {
  if (Array.isArray(detail) && detail.length > 0) {
    return detail[0].msg || `Error HTTP ${status}`;
  }
  if (detail && typeof detail === "object") {
    return detail.message || detail.code || `Error HTTP ${status}`;
  }
  if (typeof detail === "string") {
    return detail;
  }
  return `Error HTTP ${status}`;
}

function mapErrorMessage(status, detailMessage) {
  if (status >= 400 && status < 500) {
    return `Revisa proveedor/modelo: ${detailMessage}`;
  }
  return `El proveedor no pudo responder ahora (${detailMessage}). Proba reintentar o cambiar a Local.`;
}

async function sendMessage(payload) {
  const response = await fetch(`${API_BASE_URL}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });

  if (!response.ok) {
    let errorPayload = null;
    try {
      errorPayload = await response.json();
    } catch {
      errorPayload = { detail: `Error HTTP ${response.status}` };
    }

    const detailMessage = normalizeErrorPayload(errorPayload?.detail, response.status);
    const mapped = mapErrorMessage(response.status, detailMessage);
    throw new Error(mapped);
  }

  return response.json();
}

async function loadProviderMetadata() {
  try {
    const response = await fetch(`${API_BASE_URL}/chat/providers`);
    if (!response.ok) {
      throw new Error(`Error HTTP ${response.status}`);
    }
    providerMetadata = await response.json();
  } catch {
    providerMetadata = {
      default_provider: "local",
      providers: ["local", "huggingface"],
      huggingface_models: []
    };
  }

  providerEl.innerHTML = "";
  providerMetadata.providers.forEach((provider) => {
    const option = document.createElement("option");
    option.value = provider;
    option.textContent = provider === "huggingface" ? "Hugging Face" : "Local";
    providerEl.appendChild(option);
  });

  providerEl.value = providerMetadata.default_provider || "local";
  clearModelOptions(providerMetadata.huggingface_models || []);
  syncProviderUI();
}

providerEl.addEventListener("change", () => {
  syncProviderUI();
});

formEl.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = inputEl.value.trim();
  if (!text) return;

  const provider = providerEl.value || "local";
  const model = modelEl.value;
  if (provider === "huggingface" && (providerMetadata.huggingface_models || []).length === 0) {
    setComposerError("No hay modelos disponibles para Hugging Face. Verifica la configuracion del backend.");
    return;
  }
  if (provider === "huggingface" && !model) {
    setComposerError("Selecciona un modelo para usar Hugging Face.");
    return;
  }
  setComposerError();

  const payload = {
    message: text,
    session_id: SESSION_ID,
    provider
  };
  if (provider === "huggingface") {
    payload.model = model;
  }

  inputEl.value = "";
  inputEl.focus();
  addMessage(text, "user");
  addMessage("Pensando...", "bot");

  try {
    const data = await sendMessage(payload);

    const lastNode = chatEl.lastChild;
    if (lastNode && lastNode.classList && lastNode.classList.contains("bot")) {
      lastNode.remove();
    }

    addMessage(data.answer, "bot");
  } catch (error) {
    const lastNode = chatEl.lastChild;
    if (lastNode && lastNode.classList && lastNode.classList.contains("bot")) {
      lastNode.remove();
    }
    addMessage(error.message, "bot");
  }
});

loadProviderMetadata();

addMessage(
  "Hola. Soy el bot de demo. Consultame por productos, precios, stock o politicas del negocio.",
  "bot"
);
