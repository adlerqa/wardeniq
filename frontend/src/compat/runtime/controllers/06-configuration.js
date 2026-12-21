// ---- configuration ----
let LLM_SETTINGS = {};
let EMBED_SETTINGS = {};

function updateLlmFieldPlaceholders(provider, settings = LLM_SETTINGS) {
  const key = $("#cfg-llm-key");
  const endpoint = $("#cfg-llm-endpoint");
  // A server you run yourself (llama.cpp, LM Studio, Docker Model Runner, vLLM) needs no
  // key, so a custom OpenAI-compatible endpoint treats it as optional.
  const keyIsRequired = !["ollama", "bedrock", "openai-compatible", "llamacpp"].includes(provider);
  const endpointIsRequired = provider === "openai-compatible";

  if (key) {
    key.placeholder = settings.llm_api_key_set && (settings.llm_provider || "ollama") === provider
      ? "Leave blank to keep current"
      : keyIsRequired
        ? "API key is required"
        : provider === "ollama"
          ? "Optional — only for secured Ollama endpoints"
          : provider === "openai-compatible" || provider === "llamacpp"
            ? "Optional — leave blank for a server on your own computer"
            : "Optional — use an AWS IAM role or access keys";
  }

  if (endpoint) {
    const sameProvider = (settings.llm_provider || "ollama") === provider;
    const hasEndpoint = sameProvider && (provider === "ollama"
      ? settings.ollama_url_env_locked || settings.ollama_url
      : settings.llm_base_url);
    endpoint.placeholder = hasEndpoint
      ? provider === "ollama"
        ? "Blank resets to bundled Ollama"
        : "Leave blank to keep current"
      : endpointIsRequired
        ? "Custom endpoint URL is required"
        : provider === "ollama"
          ? "Optional — blank uses bundled Ollama"
          : provider === "llamacpp"
            ? "Optional — default http://host.docker.internal:8080"
            : "Optional — uses the provider default";
  }
}

function updateEmbeddingFieldPlaceholders(provider, settings = EMBED_SETTINGS) {
  const key = $("#cfg-embed-key");
  const endpoint = $("#cfg-embed-base");
  const sameProvider = (settings.embed_provider || "ollama") === provider;
  const keyIsRequired = !["ollama", "bedrock"].includes(provider);

  if (key) {
    key.placeholder = sameProvider && settings.embed_api_key_set
      ? "Leave blank to keep current"
      : keyIsRequired
        ? "API key is required"
        : provider === "ollama"
          ? "Optional — no key needed for bundled Ollama"
          : "Optional — use an AWS IAM role or access keys";
  }

  if (endpoint) {
    const hasEndpoint = sameProvider && settings.embed_base_url;
    endpoint.placeholder = hasEndpoint
      ? "Leave blank to keep current"
      : provider === "openai-compatible"
        ? "Custom endpoint URL is required"
        : provider === "ollama"
          ? "Not used with Ollama"
          : "Optional — uses the provider default";
  }
}

function updateSmtpPasswordPlaceholder(settings = {}) {
  const password = $("#cfg-smtp-pass");
  if (password) {
    password.placeholder = settings.smtp_pass_set
      ? "Leave blank to keep current"
      : "SMTP password or app password";
  }
}

async function loadConfig() {
  try {
    const s = await api("/api/settings");
    EMBED_SETTINGS = s;
    const llmProv = s.llm_provider || "ollama";
    LLM_SETTINGS = s;
    $("#cfg-llm-provider").value = llmProv;
    if ($("#cfg-llm-region")) $("#cfg-llm-region").value = s.llm_region || "";
    updateModelOptions(llmProv, s.llm_model || "");
    $("#cfg-llm-status").innerHTML = s.llm_api_key_set
      ? `<span class="ok">API key / secret configured</span>`
      : `<span class="muted">no API key set</span>`;
    // Unified Endpoint URL field: shows the Ollama URL for Ollama (with the env-lock /
    // effective-URL hint), else the provider base/endpoint URL.
    if ($("#cfg-llm-endpoint")) {
      const inp = $("#cfg-llm-endpoint"),
        hint = $("#cfg-ollama-hint");
      if (llmProv === "ollama") {
        if (s.ollama_url_env_locked) {
          inp.value = s.ollama_url_effective || "";
          inp.disabled = true;
          hint.innerHTML = `Pinned by <code>OLLAMA_URL</code> in <code>.env</code> (takes priority). Edit <code>.env</code> to change it.`;
        } else {
          inp.disabled = false;
          inp.value = s.ollama_url || "";
          hint.innerHTML = `In use: <code>${esc(s.ollama_url_effective || "")}</code>${s.ollama_url ? "" : " (bundled default)"}. Applies immediately on save — no restart.`;
        }
      } else {
        inp.disabled = false;
        inp.value = s.llm_base_url || "";
        hint.innerHTML = "";
      }
    }
    applyLlmProviderUI(llmProv);
    // Deploy-time provider lock (e.g. an air-gapped Bedrock-only client): pin the LLM
    // dropdown only. Embeddings stay the admin's choice (handled in the embed section).
    if (s.provider_lock) {
      const lp = $("#cfg-llm-provider");
      if (lp && [...lp.options].some((o) => o.value === s.provider_lock)) {
        lp.value = s.provider_lock;
        lp.disabled = true;
        applyLlmProviderUI(s.provider_lock);
      }
    }
    if ($("#cfg-jira-base")) {
      $("#cfg-jira-base").value = s.jira_base_url || "";
      $("#cfg-jira-email").value = s.jira_email || "";
      // jira_token_set only means "something is stored" -- it can be a token
      // that no longer decrypts (e.g. after an app-secret change). Only
      // jira_token_readable means it's actually usable as-is.
      $("#cfg-jira-status").innerHTML = s.jira_token_readable
        ? `<span class="ok">Jira token configured</span>`
        : s.jira_token_set
          ? `<span class="warn">saved token can't be read — re-enter it below</span>`
          : `<span class="muted">no Jira token set</span>`;
    }
    if ($("#cfg-figma-status")) {
      $("#cfg-figma-status").innerHTML = s.figma_token_set
        ? `<span class="ok">Figma token configured</span>`
        : `<span class="muted">no Figma token set</span>`;
    }
    if ($("#cfg-poll-interval")) {
      const eff = s.poll_interval_s_effective || 1800;
      $("#cfg-poll-interval").value =
        s.poll_interval_s !== "" && s.poll_interval_s != null
          ? s.poll_interval_s
          : eff;
      $("#cfg-poll-interval").min = s.poll_interval_min_s || 30;
      if ($("#cfg-poll-status")) {
        const envNote = s.poll_interval_env_writable
          ? " Saved values are also written to <code>.env</code>."
          : " Applies at runtime only — <code>.env</code> isn't writable in this deployment.";
        $("#cfg-poll-status").innerHTML =
          `In use: <code>${eff}s</code> (≈ ${(eff / 60).toFixed(eff % 60 ? 1 : 0)} min).${envNote}`;
      }
    }
    if ($("#cfg-smtp-host")) {
      $("#cfg-smtp-host").value = s.smtp_host || "";
      $("#cfg-smtp-port").value = s.smtp_port || "";
      $("#cfg-smtp-user").value = s.smtp_user || "";
      $("#cfg-smtp-from").value = s.smtp_from || "";
      $("#cfg-smtp-tls").checked = s.smtp_tls !== false;
      $("#cfg-smtp-ssl").checked = !!s.smtp_ssl;
      $("#cfg-smtp-status").innerHTML = s.smtp_configured
        ? `<span class="ok">SMTP configured${s.smtp_pass_set ? " (password saved)" : ""}</span>`
        : `<span class="warn">not configured — email sign-in unavailable</span>`;
    }
    // Embedding model
    if ($("#cfg-embed-provider")) {
      EMBED_OPTS = s.embed_model_options || {};
      const embSel = $("#cfg-embed-provider");
      embSel.value = s.embed_provider || "ollama";
      // In a locked (air-gapped) install the admin may still pick their embedder, but
      // only the offline-safe ones: the local bundled Ollama or the locked provider
      // (e.g. Bedrock). Internet embedders (OpenAI / Gemini / Voyage) are hidden.
      if (s.provider_lock) {
        const allowed = new Set(["ollama", s.provider_lock]);
        [...embSel.options].forEach((o) => {
          o.hidden = !allowed.has(o.value);
        });
        if (!allowed.has(embSel.value)) embSel.value = "ollama";
      } else {
        [...embSel.options].forEach((o) => {
          o.hidden = false;
        });
      }
      const embProv = embSel.value;
      $("#cfg-embed-base").value = s.embed_base_url || "";
      if ($("#cfg-embed-region"))
        $("#cfg-embed-region").value = s.embed_region || "";
      updateEmbedModelOptions(embProv, s.embed_model || "");
      $("#cfg-embed-status").innerHTML =
        `<span class="muted">Active: ${esc(embProv)} / ${esc(s.embed_model || "nomic-embed-text")} · ${s.embed_dim || 768}-d${s.embed_api_key_set ? " · key set" : ""}</span>`;
    }

    // Requirements and placeholders depend on the selected provider.
    updateLlmFieldPlaceholders(llmProv, s);
    updateEmbeddingFieldPlaceholders($("#cfg-embed-provider")?.value || s.embed_provider || "ollama", s);
    if ($("#cfg-jira-token")) {
      // Gate on jira_token_readable, not jira_token_set: a stored-but-
      // undecryptable token must NOT claim "leave blank to keep current" --
      // there is no readable current value to keep, and saving with it blank
      // would just re-trip Jira validation with a confusing error.
      $("#cfg-jira-token").placeholder = s.jira_token_readable
        ? "Leave blank to keep current"
        : s.jira_token_set
          ? "Saved token can't be read — re-enter it"
          : "API token is required";
    }
    if ($("#cfg-figma-token")) {
      $("#cfg-figma-token").placeholder = s.figma_token_set
        ? "Leave blank to keep current"
        : "API token is required";
    }
    updateSmtpPasswordPlaceholder(s);
    if ($("#cfg-s3-bucket")) {
      $("#cfg-s3-bucket").value = s.s3_bucket || "";
      if ($("#cfg-s3-region")) $("#cfg-s3-region").value = s.s3_region || "";
      if ($("#cfg-s3-key")) $("#cfg-s3-key").value = s.s3_access_key_id || "";
      if ($("#cfg-s3-prefix"))
        $("#cfg-s3-prefix").value = s.s3_prefix || "documents";
      if ($("#cfg-s3-endpoint"))
        $("#cfg-s3-endpoint").value = s.s3_endpoint_url || "";
      if ($("#cfg-s3-path-style"))
        $("#cfg-s3-path-style").checked =
          s.s3_force_path_style == null
            ? !!s.s3_endpoint_url
            : !!s.s3_force_path_style;
      if ($("#cfg-s3-enabled"))
        $("#cfg-s3-enabled").checked = s.s3_enabled !== false && !!s.s3_bucket;
      if ($("#cfg-s3-status")) {
        $("#cfg-s3-status").innerHTML = s.s3_configured
          ? `<span class="ok">S3 configured for bucket '${esc(s.s3_bucket)}'${s.s3_secret_access_key_set ? " (secret key saved)" : ""}</span>`
          : `<span class="muted">not configured — document storage using default local mode</span>`;
      }
    }
    if ($("#cfg-s3-secret")) {
      $("#cfg-s3-secret").placeholder = s.s3_secret_access_key_set
        ? "Leave blank to keep current"
        : "Secret Access Key (optional)";
    }

    loadDbStatus();
  } catch (e) {}
}

// ---- read-only Database status panel ----
async function loadDbStatus() {
  const box = $("#cfg-db-body");
  if (!box) return;
  box.innerHTML = skeleton.block("Loading database status");
  try {
    const d = await api("/api/db-status");
    const boot = d.boot || {};
    const err = boot.stage === "error";
    const bootMsg = formatBootStatus(boot);
    // Show only the connection status; the URL input below is always available.
    const rows = [];
    rows.push(
      dbRow(
        "Connection",
        err
          ? `<span class="err">⚠ ${esc(bootMsg.summary || "not ready")}</span>${bootBannerDetailsHtml(bootMsg.raw)}`
          : boot.ready
            ? `<span class="ok">● connected</span>`
            : `<span class="warn">● ${esc(boot.stage || "starting")}</span>`,
      ),
    );
    box.innerHTML = `<div class="db-table">${rows.join("")}</div>`;
    const sw = $("#cfg-db-switch");
    if (sw) sw.style.display = "block";
  } catch (e) {
    box.innerHTML = `<span class="err">${esc(e.message || "could not load database status")}</span>`;
    const sw = $("#cfg-db-switch");
    if (sw) sw.style.display = "block";
  }
}
// Ollama endpoint presets: point at native Ollama (uses the computer's GPU) or the
// bundled Docker container. Only fill the field — the user still clicks Save (LLM card).
// Show the Ollama-only convenience buttons only when Ollama is the provider (the
// input fields themselves stay common across every provider).
function applyLlmProviderUI(prov) {
  const presets = $("#cfg-ollama-presets");
  if (presets) presets.style.display = prov === "ollama" ? "flex" : "none";
}

if ($("#cfg-ollama-native"))
  $("#cfg-ollama-native").onclick = () => {
    const inp = $("#cfg-llm-endpoint");
    if (!inp || inp.disabled) return;
    inp.value = "http://host.docker.internal:11434";
    const h = $("#cfg-ollama-hint");
    if (h)
      h.innerHTML = `Points at Ollama on your computer (uses its GPU — much faster). <b>Important:</b> first <b>stop the bundled Ollama</b> so port 11434 is free (<code>docker compose stop ollama</code>), then <b>install Ollama</b> from ollama.com and pull a model, then click <b>Save</b>. <span class="warn">If the bundled Ollama is still running, this address just reaches it again (no speed gain).</span> On Linux, also add <code>--add-host=host.docker.internal:host-gateway</code> to the app container.`;
  };
if ($("#cfg-ollama-bundled"))
  $("#cfg-ollama-bundled").onclick = () => {
    const inp = $("#cfg-llm-endpoint");
    if (!inp || inp.disabled) return;
    inp.value = "http://ollama:11434";
    const h = $("#cfg-ollama-hint");
    if (h)
      h.innerHTML = `Set to the bundled Docker Ollama (no install, but CPU-only — slower for the language model). Click <b>Save</b> to apply.`;
  };
function dbRow(k, v) {
  return `<div class="db-r"><span class="db-k">${esc(k)}</span><span class="db-v">${v}</span></div>`;
}
if ($("#cfg-db-refresh")) $("#cfg-db-refresh").onclick = loadDbStatus;

// One simple action: copy the user's data into the database they entered, then switch
// to it. (If that database already has data, we ask once whether to overwrite it; if
// wardenIQ is busy with other work, we ask once whether to start anyway.)
async function runDbSwitch(overwrite, overrideBusy) {
  const uri = ($("#cfg-db-uri").value || "").trim();
  const st = $("#cfg-db-status"),
    btn = $("#cfg-db-switch-go"),
    lbl = "Switch to this database";
  if (!uri) {
    if (st) {
      st.classList.remove("ok", "err");
      st.innerHTML = `<span class="warn">Enter a database connection string.</span>`;
    }
    return;
  }
  btn.disabled = true;
  btn.textContent = "Starting…";
  if (st) {
    st.classList.remove("ok", "err");
    st.classList.add("is-saving");
    st.textContent = "Checking the database…";
  }
  try {
    const r = await api("/api/db-migrate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        target_uri: uri,
        overwrite: !!overwrite,
        override_busy: !!overrideBusy,
      }),
    });
    watchJob(r.job_id, (j) => {
      if (!st) return;
      if (j.status === "running") {
        st.classList.add("is-saving");
        st.classList.remove("ok", "err");
        st.textContent = `Transferring your data…${j.progress ? ` ${j.progress}%` : ""}`;
      } else if (j.status === "succeeded") {
        const res = j.result || {};
        st.classList.remove("is-saving");
        // A best-effort copy (started while busy, on request) can pass with warnings --
        // never hide those behind the plain success message.
        const warns = (res.warnings || [])
          .map((w) => `<div class="warn">${esc(w)}</div>`)
          .join("");
        // How to confirm the new database came up with working search after the restart.
        const check = res.post_restart_check
          ? `<div class="muted">${esc(res.post_restart_check)}</div>`
          : "";
        st.innerHTML = `<span class="ok">Your data has been copied to the new database.</span>${warns} Run <code>${esc(res.apply_cmd || "docker compose up -d")}</code> to finish switching.${check}`;
        $("#cfg-db-uri").value = "";
        btn.disabled = false;
        btn.textContent = lbl;
      } else {
        st.classList.remove("is-saving");
        st.innerHTML = `<span class="err">Couldn't switch: ${esc(j.error || "unknown error")}</span>`;
        btn.disabled = false;
        btn.textContent = lbl;
      }
    });
  } catch (e) {
    btn.disabled = false;
    btn.textContent = lbl;
    // If the target already has data, offer one clear yes/no instead of a separate control.
    if (!overwrite && /already contains data/i.test(e.message || "")) {
      if (
        await confirmModal({
          title: "Replace existing data?",
          body: "That database already has data in it.\n\nReplace it with your current data?",
          confirmText: "Replace data",
          danger: true,
        })
      )
        return runDbSwitch(true, overrideBusy);
      if (st) {
        st.classList.remove("is-saving");
        st.innerHTML = `<span class="muted">Cancelled — pick an empty database, or confirm replacing it.</span>`;
      }
      return;
    }
    // wardenIQ is running other work: copying a live database can capture it half-written,
    // so the server refuses unless the user explicitly accepts a best-effort snapshot.
    if (!overrideBusy && /currently busy|sync is currently running/i.test(e.message || "")) {
      if (
        await confirmModal({
          title: "wardenIQ is busy",
          body: `${e.message}\n\nCopying while it is busy is a best-effort snapshot: changes made during the copy may not be included. Start anyway?`,
          confirmText: "Start anyway",
          danger: true,
        })
      )
        return runDbSwitch(overwrite, true);
      if (st) {
        st.classList.remove("is-saving");
        st.innerHTML = `<span class="muted">Cancelled — try again once wardenIQ is idle.</span>`;
      }
      return;
    }
    if (st) {
      st.classList.remove("is-saving");
      st.innerHTML = `<span class="err">${esc(e.message)}</span>`;
    }
  }
}
if ($("#cfg-db-switch-go"))
  $("#cfg-db-switch-go").onclick = async () => {
    if (!($("#cfg-db-uri").value || "").trim()) {
      const st = $("#cfg-db-status");
      if (st) {
        st.classList.remove("ok", "err");
        st.innerHTML = `<span class="warn">Enter a database connection string.</span>`;
      }
      return;
    }
    if (
      !(await confirmModal({
        title: "Switch database?",
        body: "Copy your data to this database and switch wardenIQ to it?\n\nYour current database stays intact until you restart, so nothing is lost. The copy is a best-effort snapshot taken while wardenIQ is idle, and it is verified before wardenIQ is switched.",
        confirmText: "Switch database",
      }))
    )
      return;
    runDbSwitch(false);
  };

let EMBED_OPTS = {};
function updateEmbedModelOptions(provider, selected) {
  // Built-in embedding models only — fixed list per provider, no custom entry.
  const opts = EMBED_OPTS[provider] || [];
  const sel = $("#cfg-embed-model-select"),
    inp = $("#cfg-embed-model");
  if (!sel || !inp) return;
  if (!opts.length) {
    // No built-in list (custom OpenAI-compatible) → plain typed model name.
    sel.style.display = "none";
    inp.style.display = "block";
    inp.value = selected || "";
    return;
  }
  sel.style.display = "";
  const chosen = opts.some((m) => m.id === selected) ? selected : opts[0].id;
  sel.innerHTML = opts
    .map(
      (m) =>
        `<option value="${esc(m.id)}" ${m.id === chosen ? "selected" : ""}>${esc(m.id)} (${m.dim}-d)</option>`,
    )
    .join("");
  inp.style.display = "none";
  inp.value = sel.value;
}
if ($("#cfg-embed-provider"))
  $("#cfg-embed-provider").onchange = () => {
    const provider = $("#cfg-embed-provider").value;
    updateEmbedModelOptions(provider, "");
    updateEmbeddingFieldPlaceholders(provider);
  };
if ($("#cfg-embed-model-select"))
  $("#cfg-embed-model-select").onchange = () => {
    const inp = $("#cfg-embed-model");
    if (inp) inp.value = $("#cfg-embed-model-select").value;
  };
if ($("#cfg-embed-save"))
  $("#cfg-embed-save").onclick = async () => {
    const provider = $("#cfg-embed-provider").value;
    // Dropdown for providers with a built-in list; the text input only for providers
    // without one (custom OpenAI-compatible), which is the only time it's visible.
    const inpEl = $("#cfg-embed-model");
    const model =
      inpEl && inpEl.style.display !== "none"
        ? inpEl.value.trim()
        : $("#cfg-embed-model-select").value;
    if (!model) {
      toast("Choose or enter an embedding model", true);
      return;
    }
    if (
      !(await confirmModal({
        title: "Switch embedding model?",
        body: "This will RE-EMBED every stored vector and rebuild the search indexes. Search, dedup and Mind-Map results will be degraded until it completes.",
        confirmText: "Switch & re-embed",
        danger: true,
      }))
    )
      return;
    const btn = $("#cfg-embed-save");
    btn.disabled = true;
    $("#cfg-embed-status").textContent =
      "Validating model & measuring dimension…";
    const body = {
      provider,
      model,
      base_url: $("#cfg-embed-base").value.trim(),
      region: $("#cfg-embed-region") ? $("#cfg-embed-region").value.trim() : "",
    };
    const key = $("#cfg-embed-key").value;
    if (key) body.api_key = key;
    try {
      const r = await api("/api/embedding/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      $("#cfg-embed-status").innerHTML =
        `<span class="ok">Switching to ${esc(r.provider)}/${esc(r.model)} (${r.dim}-d) — re-embedding…</span>`;
      $("#cfg-embed-log").style.display = "block";
      $("#cfg-embed-key").value = "";
      watchJob(r.job_id, (j) => {
        renderJobLog("#cfg-embed-log", j);
        if (j.status !== "running") {
          btn.disabled = false;
          if (j.status === "failed")
            $("#cfg-embed-status").innerHTML =
              `<span class="err">Re-embed failed: ${esc(j.error || "")}</span>`;
          else {
            $("#cfg-embed-status").innerHTML =
              `<span class="ok">Done — all vectors re-embedded with ${esc(r.model)} (${r.dim}-d).</span>`;
            loadConfig();
          }
        }
      });
    } catch (e) {
      $("#cfg-embed-status").innerHTML =
        `<span class="err">${esc(e.message)}</span>`;
      toast(e.message, {
        type: "err",
        title: "Couldn't switch embedding model",
      });
      btn.disabled = false;
    }
  };

// Local Ollama models: a short list of fast, small models, grouped by the memory a computer
// needs (system RAM, or GPU memory on a machine with a discrete GPU). A model needs roughly
// its download size plus 2-3 GB for the context window and the OS. Every tag was checked to
// exist in the Ollama library and the sizes are the Q4 downloads. qwen2.5:3b and
// qwen3:4b-instruct have been run through wardenIQ's evaluation (docs/configuration.md).
// qwen2.5:7b and granite3.3:8b were measured too and dropped: slower pull-request jobs, with no
// clear quality gain (granite also wrote many empty cases), so the 16 GB group is empty and not shown. The
// 30B model is a suggestion by size and licence, not a measured result. Models that think before
// answering (qwen3:8b and larger dense Qwen3, DeepSeek-R1, gpt-oss) are left out on purpose:
// wardenIQ asks Ollama for strict JSON and does not turn their reasoning off, which makes
// them slow. A model saved earlier that is not listed here is kept and shown as the current
// setting (see updateModelOptions), so shortening this list never changes a saved choice.
const OLLAMA_MODEL_GROUPS = [
  { id: "8gb", title: "Up to 8 GB RAM / VRAM — fastest" },
  { id: "16gb", title: "16 GB RAM / VRAM — best balance" },
  { id: "32gb", title: "32 GB RAM / VRAM — high quality, still fast" },
];
const PREDEFINED_MODELS = {
  ollama: [
    { group: "8gb", id: "qwen2.5:3b", label: "Qwen 2.5 3B · 1.9 GB — built-in default, fastest, invents more details" },
    { group: "8gb", id: "qwen3:4b-instruct-2507-q4_K_M", label: "Qwen 3 4B Instruct · 2.5 GB — recommended: fewest invented details in our tests" },
    { group: "32gb", id: "qwen3:30b-a3b-instruct-2507-q4_K_M", label: "Qwen 3 30B-A3B Instruct · 19 GB — large mixture-of-experts, not yet measured by us" },
  ],
  groq: [
    { id: "llama-3.3-70b-versatile", label: "Llama 3.3 70B — best quality" },
    { id: "llama-3.1-8b-instant", label: "Llama 3.1 8B Instant — fastest" },
    { id: "llama3-70b-8192", label: "Llama 3 70B" },
    { id: "llama3-8b-8192", label: "Llama 3 8B" },
    { id: "gemma2-9b-it", label: "Gemma 2 9B" },
    { id: "mixtral-8x7b-32768", label: "Mixtral 8x7B" },
  ],
  // Curated per provider — newest flagships + balanced + cost-efficient staples.
  openai: [
    // Checked against OpenAI's models + deprecations pages on 2026-12-18. gpt-5 / gpt-5-mini
    // shut down on 2026-12-11; gpt-4o, gpt-4o-mini, gpt-4.1 and gpt-4.1-mini shut down on
    // 2027-01-14, so they are no longer offered (a saved one is still kept and shown).
    { id: "gpt-6.2-sol", label: "GPT-6.2 Sol — recommended, balanced" },
    { id: "gpt-6.3-astra", label: "GPT-6.3 Astra (newest) — most capable" },
    { id: "gpt-6.1-terra", label: "GPT-6.1 Terra — cost-efficient" },
    { id: "gpt-6-luna", label: "GPT-6 Luna — cheapest" },
    // GPT-5 models OpenAI still serves with no shutdown date (gpt-5.1 and gpt-5.4-nano
    // shut down 2027-04-01, so they are left out).
    { id: "gpt-5.6-sol", label: "GPT-5.6 Sol" },
    { id: "gpt-5.6-terra", label: "GPT-5.6 Terra" },
    { id: "gpt-5.6-luna", label: "GPT-5.6 Luna — low cost" },
    { id: "gpt-5.4-mini", label: "GPT-5.4 Mini" },
  ],
  anthropic: [
    // Checked against Anthropic's models + deprecations pages on 2026-12-18. Sonnet 4.5 retired
    // 2026-11-30, Opus 4.5 retires 2027-01-22 and Haiku 3.5 retired 2026-02-19, so they are gone.
    { id: "claude-opus-5-5", label: "Claude Opus 5.5 (newest)" },
    { id: "claude-fable-5-2", label: "Claude Fable 5.2 (newest) — most capable" },
    { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 (newest) — balanced" },
    { id: "claude-haiku-5-5", label: "Claude Haiku 5.5 (newest) — cheapest" },
    { id: "claude-opus-4-8", label: "Claude Opus 4.8" },
    { id: "claude-sonnet-5", label: "Claude Sonnet 5" },
    { id: "claude-haiku-4-5", label: "Claude Haiku 4.5" },
  ],
  gemini: [
    // Checked against Google's models + deprecations pages on 2026-12-18. gemini-2.5-pro and
    // gemini-2.5-flash shut down 2026-12-01 (Google now reroutes them to other models), and
    // gemini-3.5-flash is deprecated (rerouted to gemini-3.6-flash), so they are gone.
    { id: "gemini-3.8-flash", label: "Gemini 3.8 Flash (newest) — recommended" },
    { id: "gemini-4-carbon", label: "Gemini 4 Carbon (newest) — most capable" },
    { id: "gemini-4-neon", label: "Gemini 4 Neon" },
    { id: "gemini-4-hydrogen", label: "Gemini 4 Hydrogen" },
    { id: "gemini-3.1-pro-preview", label: "Gemini 3.1 Pro (preview)" },
    { id: "gemini-3.6-flash", label: "Gemini 3.6 Flash" },
    { id: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash-Lite — cheapest" },
  ],
  mistral: [
    { id: "mistral-large-latest", label: "Mistral Large — best quality" },
    { id: "mistral-medium-latest", label: "Mistral Medium — balanced" },
    { id: "mistral-small-latest", label: "Mistral Small — cost-efficient" },
    { id: "ministral-8b-latest", label: "Ministral 8B — cheapest" },
    { id: "open-mistral-nemo", label: "Mistral Nemo" },
    { id: "codestral-latest", label: "Codestral — code" },
  ],
  // llama.cpp server: the same three models as Ollama, as Hugging Face GGUF repos. The id is
  // exactly what `llama-server -hf` takes (repo:quant), so the hint under the box is a
  // command to copy. A llama.cpp server answers with the one model it was started with and
  // ignores the name in the request, so this choice tells the user which command to run.
  // Every repo and its Q4_K_M file was checked on Hugging Face.
  llamacpp: [
    { group: "8gb", id: "Qwen/Qwen2.5-3B-Instruct-GGUF:Q4_K_M", label: "Qwen 2.5 3B · 1.9 GB — fastest, invents more details" },
    { group: "8gb", id: "unsloth/Qwen3-4B-Instruct-2507-GGUF:Q4_K_M", label: "Qwen 3 4B Instruct · 2.5 GB — recommended: fewest invented details in our tests" },
    { group: "32gb", id: "unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF:Q4_K_M", label: "Qwen 3 30B-A3B Instruct · 19 GB — large mixture-of-experts, not yet measured by us" },
  ],
  // DeepSeek and NVIDIA: fixed endpoints, short lists of fast models. The ids come from each
  // service's own public docs/catalog; a wrong or retired id is reported when you press Save.
  deepseek: [
    { id: "deepseek-flash", label: "DeepSeek Flash — fast, low cost" },
  ],
  nvidia: [
    { id: "nvidia/nemotron-3.5-lightning-30b-a3b", label: "Nemotron 3.5 Lightning 30B-A3B — fast" },
    { id: "minimaxai/minimax-m3.1-flash", label: "MiniMax M3.1 Flash — fast" },
  ],
  "openai-compatible": [],
  // Bedrock model IDs vary by account/region and may be inference-profile ARNs, so
  // this stays free-text (empty list → the model text input is shown).
  bedrock: [],
};

// Help text under the Model box, per provider. Empty means nothing to say, so the box hides.
const MODEL_GUIDANCE = {
  ollama:
    "Not sure which model? On local Ollama, pick the group that matches your computer's RAM " +
    "(or GPU memory). qwen2.5:3b is the fast default. In our tests Qwen 3 4B Instruct invented " +
    "the fewest details and finished pull-request analysis fastest; larger models (7B and 8B) " +
    "were slower at pull-request analysis without a clear gain. Every model still invented some details, so review the " +
    "output. The 30B model is untested. See “Choosing a model” in docs/configuration.md.",
  llamacpp:
    "Runs on your own computer with no API key. Start the server with the command above, then " +
    "Save. The model that answers is the one the server was started with. Not measured with " +
    "wardenIQ, except that Qwen 2.5 3B and Qwen 3 4B Instruct are the same models as in the Ollama list.",
  deepseek:
    "Needs a DeepSeek API key (platform.deepseek.com). Not measured with wardenIQ.",
  nvidia:
    "Needs a free NVIDIA API key (build.nvidia.com); free credits and limits are set by NVIDIA " +
    "and change. Not measured with wardenIQ, and NVIDIA's JSON mode is untested here.",
  "openai-compatible":
    "For a server you run yourself (llama.cpp, LM Studio, Docker Model Runner, vLLM) or a " +
    "service not listed above. Type the model name that server uses, and its address in " +
    "Endpoint URL. Most people should pick a provider above instead.",
};
function updateModelGuidance(provider) {
  const el = $("#cfg-model-guidance");
  if (!el) return;
  const text = MODEL_GUIDANCE[provider] || "";
  el.textContent = text;
  el.style.display = text ? "" : "none";
}

function updateModelOptions(provider, selectedModel) {
  // Fixed curated dropdown of selected models per provider. Providers without a
  // list (custom OpenAI-compatible, Bedrock) fall back to a typed model id since
  // their model names are account/endpoint-specific.
  const models = PREDEFINED_MODELS[provider] || [];
  const select = $("#cfg-llm-model-select");
  const input = $("#cfg-llm-model");
  if (!select || !input) return;
  updateModelGuidance(provider);

  if (!models.length) {
    select.style.display = "none";
    input.style.display = "block";
    input.value = selectedModel || "";
    updateOllamaPullHint(provider, "");
    return;
  }

  select.style.display = "";
  // A saved model that is not in the list (an older choice, or one typed earlier) is kept as
  // the first entry and stays selected. Without this the dropdown fell back to the first
  // listed model, and pressing Save silently replaced the user's model. It is user input, so
  // it is escaped before it goes into the HTML.
  const isListed = models.some((m) => m.id === selectedModel);
  const keptCurrent =
    selectedModel && !isListed
      ? `<option value="${esc(selectedModel)}" selected>${esc(selectedModel)} — current setting</option>`
      : "";
  const sel = isListed || keptCurrent ? selectedModel : models[0].id;
  const option = (m) =>
    `<option value="${m.id}" ${m.id === sel ? "selected" : ""}>${m.label}</option>`;
  // Ollama entries carry a `group`: render one <optgroup> per memory tier, in tier order.
  // Providers without groups keep the flat list they always had.
  select.innerHTML =
    keptCurrent +
    (provider === "ollama" || provider === "llamacpp"
      ? OLLAMA_MODEL_GROUPS.map((g) => {
          const inGroup = models.filter((m) => m.group === g.id);
          return inGroup.length
            ? `<optgroup label="${g.title}">${inGroup.map(option).join("")}</optgroup>`
            : "";
        }).join("")
      : models.map(option).join(""));
  input.style.display = "none";
  input.value = select.value; // hidden input mirrors the dropdown; save reads it
  updateOllamaPullHint(provider, select.value);
}

// Under the dropdown, tell the user how to download the chosen Ollama model. The model is
// not downloaded by choosing it, and the app's own error for a missing model only appears
// after a failed run. The command differs for the bundled Docker Ollama and for an Ollama
// installed on the computer (Windows, macOS and Linux all use the same `ollama pull`).
function updateOllamaPullHint(provider, modelId) {
  const hint = $("#cfg-model-pull-hint");
  if (!hint) return;
  if (!modelId || (provider !== "ollama" && provider !== "llamacpp")) {
    hint.innerHTML = "";
    return;
  }
  const id = esc(modelId);
  if (provider === "llamacpp") {
    // -c 8192: wardenIQ's prompts fit in 8192 tokens, and an unset context makes llama-server
    // allocate the model's full (often huge) window. --host 0.0.0.0 is needed on Linux so the
    // wardenIQ container can reach the server; macOS and Windows Docker reach it without it.
    hint.innerHTML =
      `Start the server first (install llama.cpp from github.com/ggml-org/llama.cpp, or ` +
      `<code>brew install llama.cpp</code> on macOS): ` +
      `<code>llama-server -hf ${id} --port 8080 -c 8192</code> ` +
      `(add <code>--host 0.0.0.0</code> on Linux). It downloads the model on first start.`;
    return;
  }
  hint.innerHTML =
    `Download it first: <code>ollama pull ${id}</code> (Ollama on your computer) or ` +
    `<code>docker compose exec ollama ollama pull ${id}</code> (bundled Docker Ollama).`;
}

if ($("#cfg-llm-model-select")) {
  $("#cfg-llm-model-select").onchange = (e) => {
    const input = $("#cfg-llm-model");
    if (input) input.value = e.target.value; // dropdown choice → mirror to hidden input
    updateOllamaPullHint($("#cfg-llm-provider")?.value, e.target.value);
  };
}

if ($("#cfg-llm-provider")) {
  $("#cfg-llm-provider").onchange = (e) => {
    const prov = e.target.value;
    updateModelOptions(prov, "");
    applyLlmProviderUI(prov);
    updateLlmFieldPlaceholders(prov);
    // Reset the unified endpoint + its hint when switching provider families.
    const ep = $("#cfg-llm-endpoint");
    if (ep) {
      ep.disabled = false;
      ep.value = "";
    }
    const h = $("#cfg-ollama-hint");
    if (h)
      h.innerHTML =
        prov === "ollama"
          ? `Click <b>Use bundled (Docker) Ollama</b> or <b>Use Ollama on my computer</b>, or leave blank for the bundled default.`
          : "";
  };
}
async function saveConfigSection({
  buttonId,
  statusId,
  body,
  clearIds = [],
  successMessage = "Settings saved",
}) {
  const btn = $(buttonId),
    status = $(statusId);
  const originalLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Saving...";
  if (status) {
    status.classList.add("is-saving");
    status.classList.remove("ok", "err");
    status.textContent = "Checking and saving settings...";
  }
  try {
    await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    clearIds.forEach((id) => {
      if ($(id)) $(id).value = "";
    });
    await loadConfig();
    if (status) {
      status.classList.remove("is-saving");
      status.innerHTML = `<span class="ok">${esc(successMessage)}</span>`;
    }
  } catch (e) {
    if (status) {
      status.classList.remove("is-saving");
      status.innerHTML = `<span class="err">${esc(e.message)}</span>`;
    }
    throw e;
  } finally {
    btn.disabled = false;
    btn.textContent = originalLabel;
  }
}
$("#cfg-llm-save").onclick = async () => {
  const prov = $("#cfg-llm-provider").value;
  const ep = $("#cfg-llm-endpoint");
  const epv = ep ? ep.value.trim() : "";
  // Unified "Endpoint URL" field maps to the Ollama URL for Ollama, else the
  // provider base/endpoint URL (custom OpenAI-compatible or a Bedrock VPC endpoint).
  const b = {
    llm_provider: prov,
    llm_model: $("#cfg-llm-model").value.trim(),
    llm_region: $("#cfg-llm-region").value.trim(),
  };
  if (prov === "ollama") {
    if (ep && !ep.disabled) b.ollama_url = epv;
    b.llm_base_url = "";
  } else {
    b.llm_base_url = epv;
  }
  const k = $("#cfg-llm-key").value;
  if (k) b.llm_api_key = k;
  try {
    await saveConfigSection({
      buttonId: "#cfg-llm-save",
      statusId: "#cfg-llm-status",
      body: b,
      clearIds: ["#cfg-llm-key"],
      successMessage: "LLM settings saved",
    });
    // For Ollama, report what the reached instance actually has, so users can confirm
    // which Ollama answered (bundled container vs a native install).
    if (b.llm_provider === "ollama") {
      const h = $("#cfg-ollama-hint");
      if (h) {
        try {
          const r = await api("/api/llm/test", { method: "POST" });
          const n = (r.models || []).length;
          h.innerHTML = `<span class="ok">Connected to Ollama — ${n} model${n === 1 ? "" : "s"} available${n ? `: <code>${(r.models || []).slice(0, 6).map(esc).join(", ")}</code>` : ""}.</span>`;
        } catch (e) {
          h.innerHTML = `<span class="warn">Saved, but the test call to Ollama failed: ${esc(e.message)}</span>`;
        }
      }
    }
  } catch (e) {
    toast(e.message, {
      type: "err",
      title: "Couldn't save LLM settings",
    });
  }
};
$("#cfg-jira-save").onclick = async () => {
  const b = {
    jira_base_url: $("#cfg-jira-base").value.trim(),
    jira_email: $("#cfg-jira-email").value.trim(),
  };
  const t = $("#cfg-jira-token").value;
  if (t) b.jira_api_token = t;
  // Nothing entered and nothing previously configured: hitting Save here would
  // silently no-op on the backend (empty base URL/email/token all validate as
  // "unset") and still report success, which reads as "Jira is now configured."
  // Block it client-side instead of showing a false-positive "saved" message.
  const tokenAlreadySet =
    $("#cfg-jira-token").placeholder !== "API token is required";
  if (!b.jira_base_url && !b.jira_email && !t && !tokenAlreadySet) {
    toast("Enter Base URL, Email and API token to configure Jira", true);
    return;
  }
  // The stored token exists but can no longer be decrypted (see backend
  // jira_token_readable) -- leaving it blank here would just re-trip the
  // server's "all required" validation. Catch it client-side with the same
  // explanation the placeholder already gave, instead of a generic 400.
  if (!t && $("#cfg-jira-token").placeholder === "Saved token can't be read — re-enter it") {
    toast("Your saved Jira API token can no longer be read — re-enter it to save", true);
    return;
  }
  try {
    await saveConfigSection({
      buttonId: "#cfg-jira-save",
      statusId: "#cfg-jira-status",
      body: b,
      clearIds: ["#cfg-jira-token"],
      successMessage: "Jira settings saved",
    });
  } catch (e) {
    toast(e.message, {
      type: "err",
      title: "Couldn't save Jira settings",
    });
  }
};
$("#cfg-figma-save").onclick = async () => {
  const t = $("#cfg-figma-token").value;
  if (!t) {
    toast("Enter a Figma token", true);
    return;
  }
  try {
    await saveConfigSection({
      buttonId: "#cfg-figma-save",
      statusId: "#cfg-figma-status",
      body: { figma_api_token: t },
      clearIds: ["#cfg-figma-token"],
      successMessage: "Figma token saved",
    });
  } catch (e) {
    toast(e.message, {
      type: "err",
      title: "Couldn't save Figma token",
    });
  }
};
$("#cfg-poll-save").onclick = async () => {
  const v = parseInt($("#cfg-poll-interval").value, 10);
  const min = parseInt($("#cfg-poll-interval").min, 10) || 30;
  if (!Number.isFinite(v) || v < min) {
    toast(`Enter a poll interval of at least ${min} seconds`, true);
    return;
  }
  try {
    await saveConfigSection({
      buttonId: "#cfg-poll-save",
      statusId: "#cfg-poll-status",
      body: { poll_interval_s: v },
      successMessage: `Poll interval set to ${v}s (≈ ${(v / 60).toFixed(v % 60 ? 1 : 0)} min)`,
    });
    if (typeof loadSyncStatus === "function") loadSyncStatus();
  } catch (e) {
    toast(e.message, {
      type: "err",
      title: "Couldn't save poll interval",
    });
  }
};
$("#cfg-smtp-save").onclick = async () => {
  const b = {
    smtp_host: $("#cfg-smtp-host").value.trim(),
    smtp_port: parseInt($("#cfg-smtp-port").value) || null,
    smtp_user: $("#cfg-smtp-user").value.trim(),
    smtp_from: $("#cfg-smtp-from").value.trim(),
    smtp_tls: $("#cfg-smtp-tls").checked,
    smtp_ssl: $("#cfg-smtp-ssl").checked,
  };
  const p = $("#cfg-smtp-pass").value.trim();
  if (p) b.smtp_pass = p;
  try {
    await saveConfigSection({
      buttonId: "#cfg-smtp-save",
      statusId: "#cfg-smtp-status",
      body: b,
      clearIds: ["#cfg-smtp-pass"],
      successMessage: b.smtp_host ? "SMTP settings saved" : "Settings saved",
    });
  } catch (e) {
    toast(e.message, {
      type: "err",
      title: "Couldn't save SMTP settings",
    });
  }
};
$("#cfg-smtp-test").onclick = async () => {
  const st = $("#cfg-smtp-status");
  const def = $("#cfg-smtp-user").value.trim() || (ME && ME.email) || "";
  const to = (
    (await uiPrompt("Send test email", "Send a test sign-in email to:", def)) ||
    ""
  ).trim();
  if (!to) return;
  const btn = $("#cfg-smtp-test"),
    lbl = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Sending...";
  if (st) {
    st.classList.remove("ok", "err");
    st.classList.add("is-saving");
    st.textContent = "Sending test email (uses saved settings)...";
  }
  try {
    await api("/api/smtp/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: to }),
    });
    if (st) {
      st.classList.remove("is-saving");
      st.innerHTML = `<span class="ok">Test email sent to ${esc(to)} — check the inbox (and spam).</span>`;
    }
  } catch (e) {
    if (st) {
      st.classList.remove("is-saving");
      st.innerHTML = `<span class="err">${esc(e.message)}</span>`;
    }
  } finally {
    btn.disabled = false;
    btn.textContent = lbl;
  }
};

if ($("#cfg-s3-save")) {
  $("#cfg-s3-save").onclick = async () => {
    const b = {
      s3_bucket: $("#cfg-s3-bucket").value.trim(),
      s3_region: $("#cfg-s3-region").value.trim(),
      s3_access_key_id: $("#cfg-s3-key").value.trim(),
      s3_prefix: $("#cfg-s3-prefix").value.trim(),
      s3_enabled: $("#cfg-s3-enabled").checked,
      ...($("#cfg-s3-endpoint")
        ? { s3_endpoint_url: $("#cfg-s3-endpoint").value.trim() }
        : {}),
      ...($("#cfg-s3-path-style")
        ? { s3_force_path_style: $("#cfg-s3-path-style").checked }
        : {}),
    };
    const sec = $("#cfg-s3-secret").value.trim();
    if (sec) b.s3_secret_access_key = sec;
    try {
      await saveConfigSection({
        buttonId: "#cfg-s3-save",
        statusId: "#cfg-s3-status",
        body: b,
        clearIds: ["#cfg-s3-secret"],
        successMessage: b.s3_bucket
          ? "AWS S3 settings saved"
          : "Settings saved",
      });
    } catch (e) {
      toast(e.message, {
        type: "err",
        title: "Couldn't save AWS S3 settings",
      });
    }
  };
}

if ($("#cfg-s3-test")) {
  $("#cfg-s3-test").onclick = async () => {
    const st = $("#cfg-s3-status");
    const bucket = $("#cfg-s3-bucket").value.trim();
    const region = $("#cfg-s3-region").value.trim();
    const access_key_id = $("#cfg-s3-key").value.trim();
    const secret_access_key = $("#cfg-s3-secret").value.trim();
    const endpoint_url = $("#cfg-s3-endpoint")
      ? $("#cfg-s3-endpoint").value.trim()
      : undefined;
    const force_path_style = $("#cfg-s3-path-style")
      ? $("#cfg-s3-path-style").checked
      : undefined;
    if (!bucket) {
      if (st)
        st.innerHTML = `<span class="err">Enter an S3 bucket name to test connection</span>`;
      return;
    }
    const btn = $("#cfg-s3-test"),
      lbl = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Testing...";
    if (st) {
      st.classList.remove("ok", "err");
      st.classList.add("is-saving");
      st.textContent = "Testing S3 bucket connection...";
    }
    try {
      const res = await api("/api/settings/s3/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          bucket,
          region,
          access_key_id,
          secret_access_key,
          endpoint_url,
          force_path_style,
        }),
      });
      if (st) {
        st.classList.remove("is-saving");
        st.innerHTML = `<span class="ok">${esc(res.message || "Connected to AWS S3 bucket successfully")}</span>`;
      }
    } catch (e) {
      if (st) {
        st.classList.remove("is-saving");
        st.innerHTML = `<span class="err">${esc(e.message)}</span>`;
      }
    } finally {
      btn.disabled = false;
      btn.textContent = lbl;
    }
  };
}

