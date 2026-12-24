"use strict";

const $ = (id) => document.getElementById(id);
const form = $("settings-form");
const tabContent = {
    overview: [t("Statusübersicht"), t("Verbindungen und Anrufe aller überwachten Leitungen.")],
    history: [t("Anrufhistorie"), t("Alle gespeicherten eingehenden Anrufe und ihre SIP-Informationen.")],
    sip: [t("SIP-Konten"), t("Leitungen für die passive Anrufüberwachung einrichten.")],
    mqtt: ["MQTT", t("Broker-Verbindung und Home-Assistant-Discovery konfigurieren.")],
    network: [t("Netzwerk"), t("SIP-Ports und Klingeldauer festlegen.")],
};
const statusContent = {
    unconfigured: [t("Einrichtung erforderlich"), "warn"],
    starting: [t("Überwachung startet"), "accent"],
    running: [t("Überwachungsprozess aktiv"), "good"],
    retrying: [t("Neustart der Überwachung ausstehend"), "warn"],
    disconnected: [t("Administration nicht erreichbar"), "warn"],
};
let saved = null;
let draft = null;
let revision = null;
let csrf = null;
let selected = -1;
let activeTab = "overview";
let busy = false;
let statusRefreshing = false;
let lastDashboard = null;
let renderedLinesKey = null;
let selectedCall = null;
let detailRequest = 0;
let detailData = null;
let historyLine = "";
let historyPage = 1;
let historySearch = "";
let historyFrom = "";
let historyTo = "";
let historySearchTimer = null;
let historyDeletePending = null;
let historyDeleting = false;
let historyRequest = 0;
let historyRefreshing = false;
let historyData = null;
let renderedHistoryKey = null;
let renderedHistoryLinesKey = null;

const registrationStates = {
    registered: [t("Registriert"), "good"],
    registering: [t("Registrierung läuft"), "accent"],
    error: [t("Registrierungsfehler"), "error"],
    unregistered: [t("Nicht registriert"), "warn"],
    unavailable: [t("Nicht verfügbar"), ""],
};
const mqttStates = {
    connected: [t("Verbunden"), "good"],
    connecting: [t("Verbindung wird aufgebaut"), "accent"],
    error: [t("Verbindungsfehler"), "error"],
    disconnected: [t("Getrennt"), "warn"],
    unavailable: [t("Nicht verfügbar"), ""],
    not_started: [t("Nicht gestartet"), ""],
};

async function request(path, init = {}) {
    const response = await fetch(path, { cache: "no-store", ...init });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
        throw new Error(data.error ? translateServerError(data.error) : t("Verbindung fehlgeschlagen (HTTP {status}).", {status: response.status}));
    }
    return data;
}

function message(text, isError = false) {
    const target = $("message");
    target.hidden = !text;
    target.textContent = text || "";
    target.classList.toggle("error", isError);
    target.setAttribute("role", isError ? "alert" : "status");
}

function setTab(tab) {
    const changed = activeTab !== tab;
    activeTab = tab;
    for (const key of Object.keys(tabContent)) {
        $(`${key}-panel`).hidden = tab !== key;
        const button = document.querySelector(`[data-tab="${key}"]`);
        button.classList.toggle("selected", tab === key);
        if (tab === key) button.setAttribute("aria-current", "page");
        else button.removeAttribute("aria-current");
    }
    const settingsTab = tab !== "overview" && tab !== "history";
    form.hidden = !settingsTab || !draft;
    $("loading").hidden = !settingsTab || !!draft || !busy;
    $("page-title").textContent = tabContent[tab][0];
    $("breadcrumb").textContent = tab === "overview" ? t("Übersicht") : tabContent[tab][0];
    $("page-description").textContent = tabContent[tab][1];
    if (tab === "history" && (changed || !historyData)) loadHistory();
}

function dirty() {
    return JSON.stringify(draft) !== JSON.stringify(saved);
}

function updateSummary() {
    $("account-count").textContent = draft.accounts.length;
    $("broker-summary").textContent = draft.mqtt_host || t("Automatisch");
    $("broker-summary").title = draft.mqtt_host || t("Automatisch (Home Assistant)");
    $("timeout-summary").textContent = draft.ring_timeout ?? "–";
    const changed = dirty();
    $("save").disabled = !changed || busy;
    $("discard").disabled = !changed || busy;
    $("dirty-dot").className = `status-dot ${changed ? "accent" : "good"}`;
    $("dirty-label").textContent = changed ? t("Ungespeicherte Änderungen") : t("Gespeichert");
}

function renderAccounts() {
    const list = $("account-list");
    list.replaceChildren();
    const heading = document.createElement("h3");
    heading.className = "list-title";
    heading.textContent = t("Konfigurierte Leitungen");
    list.append(heading);
    if (!draft.accounts.length) {
        const empty = document.createElement("p");
        empty.className = "empty-list";
        empty.textContent = t("Noch keine Leitungen eingerichtet.");
        list.append(empty);
        return;
    }
    draft.accounts.forEach((account, index) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `account-item ${index === selected ? "active" : ""}`;
        button.setAttribute("aria-pressed", index === selected ? "true" : "false");
        button.dataset.accountIndex = String(index);
        const avatar = document.createElement("span");
        avatar.className = "account-avatar";
        avatar.textContent = (account.name || account.id || "?").slice(0, 1).toUpperCase();
        const info = document.createElement("span");
        info.className = "account-item-info";
        const name = document.createElement("strong");
        name.textContent = account.name || t("Neue Leitung");
        const detail = document.createElement("small");
        detail.textContent = `${account.id || t("Neue ID")} · ${(account.transport || "udp").toUpperCase()}`;
        const arrow = document.createElement("span");
        arrow.className = "chevron";
        arrow.innerHTML = '<svg class="fluent-icon" viewBox="0 0 24 24" aria-hidden="true"><use href="icons.svg#chevron_right"/></svg>';
        arrow.setAttribute("aria-hidden", "true");
        info.append(name, detail);
        button.append(avatar, info, arrow);
        list.append(button);
    });
}

function renderEditor() {
    const editor = $("account-editor");
    if (selected < 0 || !draft.accounts[selected]) {
        editor.innerHTML = `
            <div class="empty-editor">
                <span class="summary-icon"><svg class="fluent-icon" viewBox="0 0 24 24" aria-hidden="true"><use href="icons.svg#call"/></svg></span>
                <h2>Erstes SIP-Konto einrichten</h2>
                <p>Füge ein Konto deiner Telefonanlage hinzu, um eingehende Anrufe in Home Assistant zu sehen.</p>
                <button class="button primary" type="button" data-add-account><svg class="fluent-icon" viewBox="0 0 24 24" aria-hidden="true"><use href="icons.svg#add"/></svg> Konto hinzufügen</button>
            </div>`;
        translateMarkup(editor);
        return;
    }
    editor.innerHTML = `
        <div class="editor-header">
            <div><h2 id="editor-name"></h2><p>SIP-Kontoeinstellungen</p></div>
            <button type="button" class="button remove" id="remove-account">
                <svg class="fluent-icon" viewBox="0 0 24 24" aria-hidden="true"><use href="icons.svg#delete"/></svg> Entfernen
            </button>
        </div>
        <div class="fields">
            <label>Leitungsname <input data-account="name" required placeholder="z. B. Privat"><small>Name der Home-Assistant-Entitäten.</small></label>
            <label>Leitungs-ID <input data-account="id" required pattern="[a-z0-9_]+" spellcheck="false"><small>Dauerhafte ID für MQTT und Entitäten.</small></label>
            <label>SIP-Adresse <input data-account="uri" required placeholder="sip:100@fritz.box" spellcheck="false"></label>
            <label>Registrar <input data-account="registrar" required placeholder="sip:fritz.box" spellcheck="false"></label>
        </div>
        <h3 class="subheading">Authentifizierung</h3>
        <div class="fields">
            <label>Benutzername <input data-account="username" autocomplete="off"></label>
            <label>Passwort <div class="password-field"><input data-account="password" type="password" autocomplete="new-password"><button type="button" class="password-toggle" data-toggle-password aria-label="Passwort anzeigen">Anzeigen</button></div></label>
        </div>
        <h3 class="subheading">Verbindung</h3>
        <div class="fields">
            <label>Transport <select data-account="transport"><option value="udp">UDP</option><option value="tcp">TCP</option><option value="tls">TLS</option></select></label>
            <label>Ausgehender Proxy <input data-account="proxy" placeholder="Optional" spellcheck="false"><small>SIP-URI des ausgehenden Proxys.</small></label>
        </div>`;
    translateMarkup(editor);
    const account = draft.accounts[selected];
    $("editor-name").textContent = account.name || t("Neue Leitung");
    editor.querySelectorAll("[data-account]").forEach((input) => {
        input.value = account[input.dataset.account] ?? "";
    });
}

function render() {
    renderAccounts();
    renderEditor();
    for (const input of document.querySelectorAll("[data-setting]")) {
        const value = draft[input.dataset.setting];
        if (input.type === "checkbox") input.checked = value;
        else input.value = value ?? "";
    }
    updateSummary();
    setTab(activeTab);
}

function addAccount() {
    let number = 1;
    const ids = new Set(draft.accounts.map(account => account.id));
    while (ids.has(`leitung_${number}`)) number++;
    draft.accounts.push({
        id: `leitung_${number}`, name: "", uri: "", registrar: "",
        username: "", password: "", transport: "udp",
    });
    selected = draft.accounts.length - 1;
    render();
    document.querySelector('[data-account="name"]').focus();
}

function applyConfig(data) {
    saved = data.options;
    draft = structuredClone(saved);
    revision = data.revision;
    csrf = data.csrf ?? csrf;
    if (!draft.accounts.length) selected = -1;
    else selected = Math.max(0, Math.min(selected, draft.accounts.length - 1));
    form.hidden = false;
    $("loading").hidden = true;
    render();
}

async function loadConfig() {
    busy = true;
    try {
        const data = await request("api/config");
        applyConfig(data);
        message("");
    } catch (error) {
        $("loading").hidden = true;
        message(error.message, true);
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "button secondary";
        retry.textContent = t("Erneut versuchen");
        retry.addEventListener("click", loadConfig, { once: true });
        $("message").append(" ", retry);
    } finally {
        busy = false;
        if (draft) updateSummary();
    }
}

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function formatTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (!Number.isFinite(date.getTime())) return "";
    return new Intl.DateTimeFormat(language, {dateStyle: "short", timeStyle: "medium"}).format(date);
}

function connectionBadge(state, states, target) {
    const [label, color] = states[state] || [t("Unbekannt"), ""];
    const badge = target || element("span");
    badge.className = `connection-badge ${color}`;
    badge.replaceChildren(element("span", `status-dot ${color}`), element("span", "", label));
    return badge;
}

function renderCallStatus(status) {
    return status === "ringing" ? t("Klingelt") : status === "ended" ? t("Beendet") : t("Status unbekannt");
}

function renderCall(call, line) {
    const article = element("button", "call-entry call-entry-button");
    article.type = "button";
    article.dataset.eventId = call.event_id;
    article.setAttribute("aria-haspopup", "dialog");
    article.setAttribute("aria-label", t("SIP-Details zu {caller} an {line}", {caller: call.caller || t("unbekanntem Anrufer"), line: line.name || line.id}));
    article.addEventListener("click", () => openCallDetails(line, call));
    const heading = element("span", "call-heading");
    heading.append(element("strong", "call-caller", call.caller || t("Unbekannt")));
    const callLabel = renderCallStatus(call.status);
    heading.append(element("span", `call-state ${call.status === "ringing" ? "accent" : ""}`, callLabel));
    article.append(heading);
    if (call.from_uri) article.append(element("span", "call-uri", call.from_uri));
    const target = call.to_uri || call.request_uri;
    if (target) article.append(element("span", "call-destination", t("An {target}", {target})));
    const timestamps = element("span", "call-times");
    if (call.started_at) timestamps.append(element("span", "", t("Beginn: {time}", {time: formatTime(call.started_at)})));
    if (call.ended_at) timestamps.append(element("span", "", t("Ende: {time}", {time: formatTime(call.ended_at)})));
    article.append(timestamps);
    if (call.sip_status_code || call.sip_reason) {
        article.append(element("small", "call-result",
            [call.sip_status_code ? `SIP ${call.sip_status_code}` : "", call.sip_reason].filter(Boolean).join(" · ")));
    } else {
        const endReason = {
            ring_timeout: t("Maximale Klingeldauer erreicht"),
            app_restarted: t("Überwachung neu gestartet"),
            app_stopped: t("Überwachung beendet"),
            signaling_error: t("SIP-Signalisierungsfehler"),
        }[call.end_reason];
        if (endReason) article.append(element("small", "call-result", endReason));
    }
    article.append(element("span", "call-details-link", t("SIP-Details anzeigen ›")));
    return article;
}

function renderLine(line) {
    const article = element("article", "card line-overview");
    article.dataset.lineId = line.id;
    const header = element("div", "line-overview-header");
    const identity = element("div", "line-identity");
    const avatar = element("span", "account-avatar line-avatar", (line.name || line.id || "?").slice(0, 1).toUpperCase());
    const title = element("div", "line-title");
    title.append(element("h3", "", line.name || line.id), element("p", "line-uri", line.uri || line.id));
    const transport = element("span", "transport-tag", (line.transport || "").toUpperCase());
    title.append(transport);
    identity.append(avatar, title);
    const registration = line.registration || {};
    const status = element("div", "connection-detail");
    status.append(connectionBadge(registration.state, registrationStates));
    const reason = [registration.code ? `SIP ${registration.code}` : "", registration.reason].filter(Boolean).join(" · ");
    if (reason) status.append(element("p", "", reason));
    if (registration.changed_at) status.append(element("small", "", formatTime(registration.changed_at)));
    header.append(identity, status);
    article.append(header);
    const calls = element("div", "line-calls");
    const current = element("section", "call-column");
    current.append(element("h4", "", t("Aktuelle Anrufe")));
    if (line.current === null || line.current === undefined) {
        current.append(element("div", "call-empty unavailable", t("Nicht verfügbar")));
    } else if (!line.current.length) {
        current.append(element("div", "call-empty", t("Keiner")));
    } else {
        line.current.forEach(call => current.append(renderCall(call, line)));
    }
    const last = element("section", "call-column");
    last.append(element("h4", "", t("Letzter Anruf")));
    if (line.last) last.append(renderCall(line.last, line));
    else last.append(element("div", "call-empty", t("Keiner")));
    calls.append(current, last);
    article.append(calls);
    return article;
}

const metadataLabels = {
    event_id: t("Ereignis-ID"), call_id: t("SIP Call-ID"), line_id: t("Leitungs-ID"),
    line_name: t("Leitungsname"), account_uri: t("SIP-Konto"), transport: t("Transport"),
    source_address: t("Quelladresse"), from_uri: t("Absender (From)"), to_uri: t("Ziel (To)"),
    request_uri: "Request-URI", request_line: "Request-Line", remote_contact: "Remote Contact",
    caller: t("Anrufer"), started_at: t("Beginn"), ended_at: t("Ende"), status: t("Status"),
    end_reason: t("Abschlussgrund"), sip_status_code: t("SIP-Statuscode"), sip_reason: t("SIP-Statusmeldung"),
};

function metadataValue(key, value) {
    if (value === null || value === undefined || value === "") return "—";
    if (key === "started_at" || key === "ended_at") {
        return [formatTime(value), value].filter(Boolean).join(" · ");
    }
    if (key === "status") return `${renderCallStatus(value)} (${value})`;
    return typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
}

function renderCallDetails(data) {
    const newSelection = detailData === null;
    detailData = data.call;
    $("call-details-title").textContent = detailData.caller || t("Unbekannter Anrufer");
    $("call-details-subtitle").textContent =
        `${detailData.line_name || selectedCall.lineName} · ${renderCallStatus(detailData.status)}`;
    $("call-details-notice").hidden = data.live;
    $("call-details-notice").textContent = data.live ? "" : t("Anrufinformationen aus der gespeicherten Anrufhistorie.");
    const metadata = $("call-metadata");
    metadata.replaceChildren();
    const separatelyDisplayed = new Set(["headers", "body", "raw_invite", "raw_end_message"]);
    for (const [key, value] of Object.entries(detailData)) {
        if (separatelyDisplayed.has(key)) continue;
        const pair = element("div", "metadata-pair");
        pair.append(element("dt", "", metadataLabels[key] || key),
            element("dd", "", metadataValue(key, value)));
        metadata.append(pair);
    }
    const headerRows = $("sip-header-rows");
    headerRows.replaceChildren();
    let headerCount = 0;
    for (const [name, values] of Object.entries(detailData.headers || {})) {
        for (const value of Array.isArray(values) ? values : [values]) {
            const row = element("tr");
            row.append(element("td", "", name), element("td", "", String(value)));
            headerRows.append(row);
            headerCount++;
        }
    }
    $("header-count").textContent = t("{count} Headerwerte", {count: headerCount});
    if (!headerCount) {
        const row = element("tr");
        const cell = element("td", "", t("Keine SIP-Header verfügbar."));
        cell.colSpan = 2;
        row.append(cell);
        headerRows.append(row);
    }
    $("sip-body").textContent = detailData.body || t("Kein Nachrichteninhalt vorhanden.");
    $("sip-raw-invite").textContent = detailData.raw_invite || t("Keine INVITE-Nachricht verfügbar.");
    $("sip-raw-end").textContent = detailData.raw_end_message || "";
    $("sip-end-section").hidden = !detailData.raw_end_message;
    $("call-details-dialog").querySelectorAll("[data-copy]").forEach(button => {
        button.disabled = !detailData[button.dataset.copy];
    });
    $("call-details-loading").hidden = true;
    $("call-details-error").hidden = true;
    $("call-details-nav").hidden = false;
    $("call-details-content").hidden = false;
    if (newSelection) $("call-details-content").scrollTop = 0;
}

async function loadCallDetails() {
    const selection = selectedCall;
    const requestId = ++detailRequest;
    try {
        const data = await request(`api/calls/${encodeURIComponent(selection.lineId)}/${encodeURIComponent(selection.eventId)}`, {
            signal: AbortSignal.timeout(6000),
        });
        if (requestId === detailRequest && selectedCall) renderCallDetails(data);
    } catch (error) {
        if (requestId !== detailRequest || !selectedCall) return;
        if (detailData) {
            $("call-details-notice").hidden = false;
            $("call-details-notice").textContent = t("Details konnten nicht aktualisiert werden. Die zuletzt geladenen Informationen bleiben sichtbar.");
        } else {
            $("call-details-loading").hidden = true;
            $("call-details-error").hidden = false;
            $("call-details-error").textContent = error.message;
        }
    }
}

function openCallDetails(line, call) {
    selectedCall = {
        lineId: line.id, lineName: line.name || line.id, eventId: call.event_id,
        signature: JSON.stringify(call),
    };
    detailData = null;
    $("call-details-origin").textContent = activeTab === "history" ? t("Anrufhistorie") : t("Statusübersicht");
    $("call-details-title").textContent = call.caller || t("Unbekannter Anrufer");
    $("call-details-subtitle").textContent = `${selectedCall.lineName} · ${renderCallStatus(call.status)}`;
    $("call-copy-status").textContent = "";
    $("call-details-error").hidden = true;
    $("call-details-nav").hidden = true;
    $("call-details-content").hidden = true;
    $("call-details-loading").hidden = false;
    $("call-details-dialog").showModal();
    loadCallDetails();
}

function refreshOpenCall(data) {
    if (!selectedCall) return;
    const line = (data.lines || []).find(item => item.id === selectedCall.lineId);
    const call = [ ...(line?.current || []), line?.last ].find(item => item?.event_id === selectedCall.eventId);
    refreshSelectedCall(call);
}

function refreshSelectedCall(call) {
    if (!call) return;
    const signature = JSON.stringify(call);
    if (signature !== selectedCall.signature) {
        selectedCall.signature = signature;
        loadCallDetails();
    }
}

function historyCell(label, text, secondary) {
    const cell = element("td");
    cell.dataset.label = label;
    cell.append(element("strong", "", text || "—"));
    if (secondary) cell.append(element("small", "", secondary));
    return cell;
}

function renderHistoryRow(call) {
    const row = element("tr", "history-row");
    row.dataset.eventId = call.event_id;
    row.dataset.lineId = call.line_id;
    row.append(historyCell(t("Beginn"), formatTime(call.started_at)));
    row.append(historyCell(t("Leitung"), call.line_name || call.line_id));
    row.append(historyCell(t("Anrufer"), call.caller || t("Unbekannt"), call.from_uri));
    const status = element("td");
    status.dataset.label = "Status";
    const state = element("span", `history-status ${call.status}`);
    const color = call.status === "ringing" ? "accent" : "";
    state.append(element("span", `status-dot ${color}`), element("span", "", renderCallStatus(call.status)));
    status.append(state);
    if (call.sip_status_code) {
        status.append(element("small", "", [`SIP ${call.sip_status_code}`, call.sip_reason].filter(Boolean).join(" · ")));
    }
    row.append(status);
    row.append(historyCell(t("Ende"), formatTime(call.ended_at)));
    const action = element("td");
    const actions = element("div", "history-row-actions");
    const button = element("button", "history-details-button", t("Details ›"));
    button.type = "button";
    button.dataset.eventId = call.event_id;
    button.dataset.lineId = call.line_id;
    button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-label", t("SIP-Details zu {caller} an {line}", {caller: call.caller || t("unbekanntem Anrufer"), line: call.line_name || call.line_id}));
    const remove = element("button", "history-delete-button");
    remove.type = "button";
    remove.title = t("Anruf löschen");
    remove.setAttribute("aria-label", t("Anruf von {caller} löschen", {caller: call.caller || t("unbekanntem Anrufer")}));
    remove.innerHTML = '<svg class="fluent-icon" viewBox="0 0 24 24" aria-hidden="true"><use href="icons.svg#delete"/></svg>';
    remove.addEventListener("click", event => {
        event.stopPropagation();
        openHistoryDeletion({line: call.line_id, event_id: call.event_id, name: call.line_name || call.line_id,
                             caller: call.caller || t("Unbekannt")});
    });
    actions.append(button, remove);
    action.append(actions);
    row.append(action);
    row.addEventListener("click", () => openCallDetails({id: call.line_id, name: call.line_name}, call));
    return row;
}

function renderHistory(data) {
    historyData = data;
    historyPage = data.page;
    csrf = data.csrf ?? csrf;
    $("history-grand-total").textContent = String(data.grand_total);
    $("history-result-count").textContent = data.total === 1 ? t("1 Anruf") : t("{count} Anrufe · Neueste zuerst", {count: data.total});
    const filter = $("history-line-filter");
    const filterKey = JSON.stringify(data.lines);
    if (renderedHistoryLinesKey !== filterKey) {
        renderedHistoryLinesKey = filterKey;
        const options = [element("option", "", t("Alle Leitungen"))];
        options[0].value = "";
        for (const line of data.lines) {
            const option = element("option", "", `${line.name} (${line.count})${line.configured ? "" : t(" · archiviert")}`);
            option.value = line.id;
            options.push(option);
        }
        filter.replaceChildren(...options);
    }
    filter.value = historyLine;
    const selectedLine = data.lines.find(line => line.id === historyLine);
    if (historyLine && !selectedLine) {
        historyLine = "";
        historyPage = 1;
        loadHistory();
        return;
    }
    const deleteLine = $("delete-line-history");
    deleteLine.disabled = !selectedLine?.count || historyDeleting;
    deleteLine.title = selectedLine ? t("Gesamte Historie von {line} löschen", {line: selectedLine.name}) : t("Eine Leitung auswählen");
    $("history-loading").hidden = true;
    $("history-error").hidden = true;
    $("history-empty").hidden = data.calls.length > 0;
    $("history-results").hidden = !data.calls.length;
    $("history-empty-description").textContent = historySearch || historyFrom || historyTo ?
        t("Für diese Such- und Datumsfilter wurden keine Anrufe gefunden.") : historyLine ?
        t("Für diese Leitung sind noch keine Anrufe gespeichert.") : t("Eingehende Anrufe werden hier automatisch gespeichert.");
    $("history-page-info").textContent = t("Seite {page} von {pages}", {page: data.page, pages: data.page_count});
    $("history-prev").disabled = data.page <= 1;
    $("history-next").disabled = data.page >= data.page_count;
    const key = JSON.stringify(data.calls);
    if (key !== renderedHistoryKey) {
        renderedHistoryKey = key;
        $("history-rows").replaceChildren(...data.calls.map(renderHistoryRow));
    }
    if (selectedCall) {
        const call = data.calls.find(item => item.line_id === selectedCall.lineId && item.event_id === selectedCall.eventId);
        refreshSelectedCall(call);
    }
}

async function loadHistory(background = false) {
    if (background && (historyRefreshing || historyDeleting)) return;
    const requestId = ++historyRequest;
    if (historyFrom && historyTo && historyFrom > historyTo) {
        historyRefreshing = false;
        $("history-loading").hidden = true;
        $("history-error").hidden = false;
        $("history-error").textContent = t("Das Von-Datum darf nicht nach dem Bis-Datum liegen.");
        return;
    }
    historyRefreshing = true;
    if (!background) {
        $("history-error").hidden = true;
        $("history-loading").hidden = false;
        $("history-results").hidden = true;
        $("history-empty").hidden = true;
    }
    try {
        const query = new URLSearchParams({page: String(historyPage)});
        if (historyLine) query.set("line", historyLine);
        if (historySearch.trim()) query.set("search", historySearch.trim());
        if (historyFrom) query.set("from", localDateBoundary(historyFrom, false));
        if (historyTo) query.set("to", localDateBoundary(historyTo, true));
        const data = await request(`api/history?${query}`, {signal: AbortSignal.timeout(6000)});
        if (requestId === historyRequest) renderHistory(data);
    } catch (error) {
        if (requestId === historyRequest) {
            $("history-loading").hidden = true;
            $("history-error").hidden = false;
            $("history-error").textContent = error.message;
        }
    } finally {
        if (requestId === historyRequest) historyRefreshing = false;
    }
}

function localDateBoundary(value, nextDay) {
    const date = new Date(`${value}T00:00:00`);
    if (nextDay) date.setDate(date.getDate() + 1);
    return date.toISOString();
}

function openHistoryDeletion(selection) {
    if (historyDeleting) return;
    historyDeletePending = selection;
    const wholeLine = selection.all === true;
    $("delete-history-title").textContent = wholeLine ? t("Leitungshistorie löschen?") : t("Anruf löschen?");
    $("delete-history-description").textContent = wholeLine ?
        t("Die gesamte Historie der Leitung „{line}“ (derzeit {count} {calls}) wird gelöscht, einschließlich Einträge außerhalb des aktuellen Filters.", {line: selection.name, count: selection.count, calls: t(selection.count === 1 ? t("Anruf") : t("Anrufe"))}) :
        t("Der Anruf von „{caller}“ an „{line}“ wird endgültig aus der Historie gelöscht.", {caller: selection.caller, line: selection.name});
    $("delete-history-error").hidden = true;
    $("delete-history-dialog").showModal();
}

async function confirmHistoryDeletion() {
    if (!historyDeletePending || historyDeleting) return;
    const selection = historyDeletePending;
    historyDeleting = true;
    historyRequest++;
    historyRefreshing = false;
    $("confirm-delete-history").disabled = true;
    $("cancel-delete-history").disabled = true;
    try {
        const payload = selection.all ? {line: selection.line, all: true} :
            {line: selection.line, event_id: selection.event_id};
        const result = await request("api/history/delete", {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-TeleMQTT-Bridge-CSRF": csrf},
            body: JSON.stringify(payload),
            signal: AbortSignal.timeout(15000),
        });
        const feedback = $("history-feedback");
        feedback.textContent = result.deleted === 1 ? t("Anruf gelöscht.") :
            result.deleted ? t("{count} Anrufe der Leitung gelöscht.", {count: result.deleted}) : t("Keine gespeicherten Anrufe zum Löschen vorhanden.");
        feedback.hidden = false;
        $("delete-history-dialog").close();
        historyPage = 1;
        await loadHistory();
        await refreshStatus();
    } catch (error) {
        $("delete-history-error").hidden = false;
        $("delete-history-error").textContent = error.message;
    } finally {
        historyDeleting = false;
        $("confirm-delete-history").disabled = false;
        $("cancel-delete-history").disabled = false;
        if (historyData) {
            const selectedLine = historyData.lines.find(line => line.id === historyLine);
            $("delete-line-history").disabled = !selectedLine?.count;
        }
    }
}

async function copyDetails(field) {
    const value = detailData?.[field];
    if (typeof value !== "string" || !value) return;
    try {
        if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(value);
        } else {
            throw new Error("Clipboard unavailable");
        }
        $("call-copy-status").textContent = t("In die Zwischenablage kopiert.");
    } catch {
        const buffer = element("textarea", "clipboard-buffer");
        buffer.value = value;
        $("call-details-dialog").append(buffer);
        buffer.select();
        let copied = false;
        try {
            copied = document.execCommand("copy");
        } catch {
            copied = false;
        }
        buffer.remove();
        $("call-copy-status").textContent = copied ? t("In die Zwischenablage kopiert.") :
            t("Kopieren nicht verfügbar. Den Nachrichtentext kannst du direkt markieren.");
    }
}

function renderOverview(data) {
    const lines = data.lines || [];
    const mqtt = data.mqtt || {state: "unavailable"};
    const [mqttLabel] = mqttStates[mqtt.state] || [t("Unbekannt")];
    const total = lines.length;
    const registered = lines.filter(line => line.registration?.state === "registered").length;
    const active = lines.reduce((sum, line) => sum + (line.current?.length || 0), 0);
    $("registered-count").textContent = data.live || !total ? `${registered} / ${total}` : `– / ${total}`;
    $("registered-detail").textContent = total ? t("{count} konfigurierte Leitungen", {count: total}) : t("Keine Konten eingerichtet");
    $("active-call-count").textContent = data.live ? String(active) : "–";
    $("active-call-detail").textContent = data.live ? (active ? t("Klingelnde Anrufe") : t("Derzeit kein Anruf")) : t("Keine Live-Daten");
    $("mqtt-state").textContent = mqttLabel;
    $("mqtt-state").title = mqttLabel;
    const address = mqtt.host ? `${mqtt.host}${mqtt.port ? `:${mqtt.port}` : ""}` : t("Automatische Broker-Ermittlung");
    $("mqtt-broker-detail").textContent = address;
    $("mqtt-broker-detail").title = address;
    $("mqtt-overview-address").textContent = mqtt.host ?
        `${address} · ${mqtt.tls ? "TLS" : "TCP"}` : address;
    connectionBadge(mqtt.state, mqttStates, $("mqtt-badge"));
    $("mqtt-overview-reason").textContent = mqtt.reason ? translateServerError(mqtt.reason) : "";
    $("mqtt-overview-updated").textContent = mqtt.changed_at ? t("Seit {time}", {time: formatTime(mqtt.changed_at)}) : "";
    $("overview-updated").textContent = data.live ?
        t("Live · Stand {time} · Aktualisierung alle 2 Sekunden", {time: formatTime(data.updated_at)}) :
        total ? t("Live-Daten derzeit nicht verfügbar. Letzte Anrufe aus dem Speicher.") : t("Noch keine SIP-Konten eingerichtet.");
    const linesKey = JSON.stringify([lines, !!data.unreachable]);
    if (renderedLinesKey === linesKey) return;
    renderedLinesKey = linesKey;
    const container = $("overview-lines");
    container.replaceChildren();
    if (total) {
        for (const line of lines) container.append(renderLine(line));
    } else {
        const empty = element("section", "card overview-empty");
        if (data.unreachable) {
            empty.append(element("h2", "", t("Status nicht verfügbar")),
                element("p", "", t("Die Verbindung zur Administration wird erneut aufgebaut.")));
        } else {
            empty.append(element("h2", "", t("Keine Leitungen eingerichtet")),
                element("p", "", t("Richte ein SIP-Konto ein, um Registrierung und Anrufe zu überwachen.")));
            const button = element("button", "button primary", t("SIP-Konten einrichten"));
            button.type = "button";
            button.addEventListener("click", () => setTab("sip"));
            empty.append(button);
        }
        container.append(empty);
    }
}

async function refreshStatus() {
    if (statusRefreshing) return;
    statusRefreshing = true;
    $("refresh-overview").disabled = true;
    let state, version;
    try {
        const data = await request("api/status", {signal: AbortSignal.timeout(6000)});
        state = data.monitor;
        version = data.version;
        lastDashboard = data;
        renderOverview(data);
        refreshOpenCall(data);
    } catch {
        state = "disconnected";
        const lines = (lastDashboard?.lines || []).map(line => ({
            ...line, registration: {state: "unavailable"}, current: null,
            last: line.last?.status === "ringing" ? {...line.last, status: "unknown"} : line.last,
        }));
        renderOverview({live: false, lines, unreachable: true, mqtt: {state: "unavailable"}});
        refreshOpenCall({lines});
        $("overview-updated").textContent = t("Status konnte nicht abgerufen werden. Verbindung wird erneut versucht.");
    } finally {
        statusRefreshing = false;
        $("refresh-overview").disabled = false;
    }
    const [label, color] = statusContent[state] || statusContent.disconnected;
    $("sidebar-status").textContent = label;
    $("monitor-label").textContent = label;
    $("sidebar-dot").className = `status-dot ${color}`;
    $("monitor-badge").querySelector(".status-dot").className = `status-dot ${color}`;
    if (version) $("version").textContent = `${t("Version")} ${version}`;
}

document.querySelector("nav").addEventListener("click", (event) => {
    const button = event.target.closest("[data-tab]");
    if (button) setTab(button.dataset.tab);
});
$("refresh-overview").addEventListener("click", refreshStatus);
$("refresh-history").addEventListener("click", () => loadHistory());
$("history-line-filter").addEventListener("change", (event) => {
    historyLine = event.target.value;
    historyPage = 1;
    loadHistory();
});
$("history-search").addEventListener("input", (event) => {
    historySearch = event.target.value;
    historyPage = 1;
    clearTimeout(historySearchTimer);
    historySearchTimer = setTimeout(() => loadHistory(), 250);
});
for (const id of ["history-from", "history-to"]) {
    $(id).addEventListener("change", () => {
        historyFrom = $("history-from").value;
        historyTo = $("history-to").value;
        historyPage = 1;
        loadHistory();
    });
}
$("history-reset").addEventListener("click", () => {
    clearTimeout(historySearchTimer);
    historyLine = "";
    historySearch = "";
    historyFrom = "";
    historyTo = "";
    historyPage = 1;
    $("history-line-filter").value = "";
    $("history-search").value = "";
    $("history-from").value = "";
    $("history-to").value = "";
    $("history-feedback").hidden = true;
    loadHistory();
});
$("delete-line-history").addEventListener("click", () => {
    const line = historyData?.lines.find(item => item.id === historyLine);
    if (line?.count) openHistoryDeletion({line: line.id, name: line.name, count: line.count, all: true});
});
$("cancel-delete-history").addEventListener("click", () => $("delete-history-dialog").close());
$("confirm-delete-history").addEventListener("click", confirmHistoryDeletion);
$("delete-history-dialog").addEventListener("cancel", event => {
    if (historyDeleting) event.preventDefault();
});
$("delete-history-dialog").addEventListener("close", () => {
    historyDeletePending = null;
});
$("history-prev").addEventListener("click", () => {
    historyPage = Math.max(1, historyPage - 1);
    loadHistory();
});
$("history-next").addEventListener("click", () => {
    historyPage++;
    loadHistory();
});
$("close-call-details").addEventListener("click", () => $("call-details-dialog").close());
$("close-call-details-footer").addEventListener("click", () => $("call-details-dialog").close());
$("call-details-dialog").addEventListener("click", (event) => {
    const button = event.target.closest("[data-copy]");
    if (button) copyDetails(button.dataset.copy);
    const jump = event.target.closest("[data-detail-section]");
    if (jump) $(jump.dataset.detailSection).scrollIntoView({block: "start"});
});
$("call-details-dialog").addEventListener("close", () => {
    const previous = selectedCall;
    selectedCall = null;
    detailData = null;
    detailRequest++;
    // Drop sensitive message content from the DOM when the dialog is closed.
    for (const id of ["call-metadata", "sip-header-rows", "sip-body", "sip-raw-invite", "sip-raw-end"]) {
        $(id).replaceChildren();
    }
    if (previous) {
        const panel = activeTab === "history" ? $("history-panel") : $("overview-panel");
        const button = [...panel.querySelectorAll(".call-entry-button, .history-details-button")].find(item =>
            item.dataset.eventId === previous.eventId &&
            (item.dataset.lineId || item.closest("[data-line-id]")?.dataset.lineId) === previous.lineId);
        button?.focus({preventScroll: true});
    }
});

form.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button || !draft) return;
    if (button.id === "add-account" || button.hasAttribute("data-add-account")) {
        addAccount();
    } else if (button.id === "remove-account") {
        draft.accounts.splice(selected, 1);
        selected = Math.min(selected, draft.accounts.length - 1);
        render();
    } else if (button.hasAttribute("data-account-index")) {
        selected = Number(button.dataset.accountIndex);
        renderAccounts();
        renderEditor();
    } else if (button.hasAttribute("data-toggle-password")) {
        const input = button.parentElement.querySelector("input");
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        button.textContent = show ? t("Verbergen") : t("Anzeigen");
        button.setAttribute("aria-label", show ? t("Passwort verbergen") : t("Passwort anzeigen"));
    }
});

form.addEventListener("input", (event) => {
    if (!draft) return;
    const input = event.target;
    if (input.hasAttribute("data-account")) {
        const field = input.dataset.account;
        const account = draft.accounts[selected];
        if (field === "proxy" && !input.value) delete account[field];
        else account[field] = input.value;
        if (["name", "id", "transport"].includes(field)) {
            $("editor-name").textContent = account.name || t("Neue Leitung");
            renderAccounts();
        }
    } else if (input.hasAttribute("data-setting")) {
        const value = input.type === "checkbox" ? input.checked :
            input.type === "number" ? input.valueAsNumber : input.value;
        draft[input.dataset.setting] = value;
    } else return;
    updateSummary();
});

$("discard").addEventListener("click", loadConfig);
form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || !dirty()) return;
    busy = true;
    form.inert = true;
    $("dirty-label").textContent = t("Wird gespeichert …");
    try {
        const data = await request("api/config", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-TeleMQTT-Bridge-CSRF": csrf },
            body: JSON.stringify({ options: draft, revision }),
        });
        applyConfig(data);
        message(t("Einstellungen gespeichert. Die SIP-Überwachung übernimmt die Konfiguration."));
        await refreshStatus();
    } catch (error) {
        message(error.message, true);
    } finally {
        busy = false;
        form.inert = false;
        updateSummary();
    }
});

window.addEventListener("beforeunload", (event) => {
    if (draft && dirty()) {
        event.preventDefault();
        event.returnValue = "";
    }
});

loadConfig();
refreshStatus();
setInterval(refreshStatus, 2000);
setInterval(() => {
    if (activeTab === "history" && historyPage === 1) loadHistory(true);
}, 2000);
