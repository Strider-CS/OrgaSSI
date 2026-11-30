"use strict";

document.getElementById("form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const err = document.getElementById("erreur");
  const bouton = ev.target.querySelector("button");
  err.hidden = true;
  bouton.disabled = true;
  try {
    const r = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Requested-With": "OrgaSSI" },
      body: JSON.stringify({
        login: document.getElementById("login").value,
        mdp: document.getElementById("mdp").value,
      }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.erreur || `Erreur ${r.status}`);
    location.replace("/" + location.hash);
  } catch (e) {
    err.textContent = e.message;
    err.hidden = false;
    document.getElementById("mdp").value = "";
    document.getElementById("mdp").focus();
  }
  bouton.disabled = false;
});
