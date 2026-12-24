"use strict";
const languageKey = "telemqtt-bridge.language";
let preference;
try { preference = localStorage.getItem(languageKey); } catch { /* Storage may be disabled. */ }
const language = [preference, ...navigator.languages.map(value => value.split("-")[0]), "de"]
    .find(value => Object.hasOwn(languageNames, value));
function t(key, values = {}) {
    return (translations[language]?.[key] ?? key).replace(/\{(\w+)\}/g,
        (match, name) => Object.hasOwn(values, name) ? values[name] : match);
}
function translateMarkup(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const node = walker.currentNode;
        const key = node.nodeValue.trim();
        if (key && t(key) !== key) node.nodeValue = node.nodeValue.replace(key, t(key));
    }
    for (const element of root.querySelectorAll("[placeholder], [title], [aria-label]")) {
        for (const attribute of ["placeholder", "title", "aria-label"]) {
            if (element.hasAttribute(attribute)) element.setAttribute(attribute, t(element.getAttribute(attribute)));
        }
    }
}
document.documentElement.lang = language;
translateMarkup(document.body);
const languageSelect = document.getElementById("language-select");
for (const [code, name] of Object.entries(languageNames)) languageSelect.add(new Option(name, code));
languageSelect.value = language;
languageSelect.addEventListener("change", () => {
    try { localStorage.setItem(languageKey, languageSelect.value); } catch { /* Storage may be disabled. */ }
    location.reload();
});

// Translate locally generated server errors with named placeholders. SIP server
// responses and arbitrary upstream errors are preserved as received.
function translateServerError(message) {
    if (!translations[language] || typeof message !== "string") return message;
    if (Object.hasOwn(translations[language], message)) return t(message);
    for (const key of Object.keys(translations[language])) {
        const names = [...key.matchAll(/\{(line|key|limit)\}/g)].map(match => match[1]);
        if (!names.length) continue;
        const pattern = key.split(/\{(?:line|key|limit)\}/g)
            .map(part => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("(.+?)");
        const result = message.match(new RegExp(`^${pattern}$`));
        if (result) return t(key, Object.fromEntries(names.map((name, index) => [name, result[index + 1]])));
    }
    return message;
}
