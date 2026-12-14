"use strict";
const byId = id => document.getElementById(id);
const button = byId("reveal");
const message = byId("message");
const id = location.hash.slice(1);
const test = id === "00000000-0000-0000-0000-000000000000";
let closed = false;
let sent = false;

function finish(text) {
  closed = true;
  byId("secret").textContent = "";
  byId("terminal").hidden = button.hidden = true;
  message.textContent = text;
}

function clearDisplay() {
  if (!closed && sent) finish("Display closed. Check the pickup record if you didn’t receive the password.");
}

byId("clear").onclick = () => finish("Password cleared. Confirm handoff only after verified delivery.");
window.addEventListener("pagehide", clearDisplay);
window.addEventListener("hashchange", () => {
  finish("Opening proposal…");
  location.reload();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearDisplay();
});

if (/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id)) {
  byId("reference").textContent = id;
  byId("proposal").hidden = false;
  message.textContent = "Verify the proposal in Workday first. The password displays once and clears after 2 minutes or when you leave this tab.";
  if (test) {
    byId("proposal").hidden = true;
    document.querySelector("h1").textContent = "Test browser pickup";
    message.textContent = "Check this device with a sample message. No password will be collected.";
    button.textContent = "Run test";
  }
  button.hidden = false;
}

button.onclick = async () => {
  if (button.disabled || closed) return;
  button.disabled = true;
  message.textContent = "Preparing your private display…";
  try {
    const pair = await crypto.subtle.generateKey({
      name: "RSA-OAEP", modulusLength: 2048, publicExponent: new Uint8Array([1,0,1]), hash: "SHA-256"
    }, false, ["encrypt","decrypt"]);
    const spki = await crypto.subtle.exportKey("spki", pair.publicKey);
    const key = btoa(String.fromCharCode(...new Uint8Array(spki)));
    if (closed || document.hidden) return finish("Open the link again to start pickup.");
    sent = true;
    const response = await fetch("/reveal", {
      method: "POST", cache: "no-store", redirect: "error", mode: "same-origin",
      headers: {"Content-Type": "application/json", "X-GAMCP-Pickup": "reveal"},
      body: JSON.stringify({id,key})
    });
    if (response.status === 403) return finish("Connect with the authorized Tailscale account and reopen the link.");
    if (response.status === 409) return finish("No password available. Check creation, expiry and prior pickup in Workday.");
    if (!response.ok) throw new Error();
    const bytes = await crypto.subtle.decrypt({
      name: "RSA-OAEP", label: new TextEncoder().encode(id)
    }, pair.privateKey, await response.arrayBuffer());
    if (closed || document.hidden) return;
    button.hidden = byId("proposal").hidden = true;
    message.textContent = "Keep this tab open. The password clears in 2 minutes or when you leave.";
    if (test) return finish(new TextDecoder().decode(bytes) + ". No password was collected.");
    byId("secret").textContent = new TextDecoder().decode(bytes);
    byId("terminal").hidden = false;
    setTimeout(clearDisplay, 120000);
  } catch {
    finish(sent ? "Pickup interrupted. Check the custody record before retrying." : "Use a current browser with Web Crypto enabled.");
  }
};
