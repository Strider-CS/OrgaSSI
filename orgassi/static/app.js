"use strict";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi"];
const JOURS_COURTS = ["Lu", "Ma", "Me", "Je", "Ve"];
const ddmm = (iso) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
const jourSemaine = (iso) => JOURS[(new Date(iso + "T12:00:00").getDay() + 6) % 7];

const S = { sid: null, etat: null, survol: null, menu: null, equipe: null };

// --------------------------------------------------------------------------
// API
// --------------------------------------------------------------------------
async function api(url, { method = "GET", body } = {}) {
  const r = await fetch(url, {
    method, headers: { "Content-Type": "application/json", "X-Requested-With": "OrgaSSI" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (r.status === 401) { location.replace("/login" + location.hash); throw new Error("Session expirée"); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.erreur || `Erreur ${r.status}`);
  return d;
}

async function charger(sid) {
  try {
    S.etat = await api(`/api/semaine/${sid}`);
    S.sid = S.etat.semaine;
    history.replaceState(null, "", `#${S.sid}`);
    fermerMenu();
    rendre();
  } catch (e) { toast(e.message, { erreur: true }); }
}

async function annuler() {
  try {
    const d = await api("/api/annuler", { method: "POST" });
    await charger(d.semaine === S.sid ? S.sid : d.semaine);
    toast(d.message);
  } catch (e) { toast(e.message, { erreur: true }); }
}
const ANNULER = { label: "Annuler", fn: annuler };

async function agir(nom, date, action, extra = {}) {
  try {
    const d = await api(`/api/semaine/${S.sid}/cellule`, {
      method: "POST", body: { nom, date, action, ...extra },
    });
    S.etat = d.etat;
    fermerMenu();
    rendre();
    const actions = [ANNULER];
    if (trous()) actions.push({ label: "Compléter les trous", fn: () => proposer("completer") });
    toast(d.message, { actions });
  } catch (e) { toast(e.message, { erreur: true }); }
}

async function proposer(mode) {
  if (mode === "tout" && S.etat.planning &&
      !confirm("Recalculer toute la semaine ? Vos ajustements manuels seront remplacés.")) return;
  try {
    const d = await api(`/api/semaine/${S.sid}/proposer`, { method: "POST", body: { mode } });
    S.etat = d.etat;
    rendre();
    toast(d.message, { actions: [ANNULER] });
  } catch (e) { toast(e.message, { erreur: true }); }
}

// Des cases vides qu'on peut remplir automatiquement ?
const trous = () => S.etat.planning &&
  S.etat.colonnes.some((c) => !c.ferie && c.manque.length && c.nb_dispo >= 2);

// --------------------------------------------------------------------------
// Rendu
// --------------------------------------------------------------------------
function libellePref(p, court = false) {
  const verbe = p.type === "prefere" ? (court ? "préf." : "Préfère") : (court ? "évite" : "Évite");
  const jour = p.jour ? (court ? p.jour.slice(0, 3) + "." : p.jour) : "";
  return [verbe, p.role || (court ? "" : "tout rôle"), jour].filter(Boolean).join(" ");
}

function rendre() {
  const e = S.etat;
  $("#titre").textContent = `Semaine ${e.numero}`;
  $("#periode").textContent = e.periode;
  const rac = $("#raccourci-sem");
  if (e.semaine === e.prochaine) { rac.textContent = "Cette semaine"; rac.dataset.sid = e.courante; }
  else { rac.textContent = "Semaine prochaine"; rac.dataset.sid = e.prochaine; }

  const a = e.aujourdhui;
  $("#aujourdhui").innerHTML = a
    ? `<span class="muted">${esc(a.libelle)}</span>` + (a.SOC !== undefined
      ? `<i class="pastille soc">SOC</i>${esc(a.SOC || "—")} <i class="pastille bal">BAL</i>${esc(a.BAL || "—")}`
      : "")
    : "";

  // Statut + boutons
  const p = e.planning, chg = e.envoi.changements, nbChg = chg.length;
  let statut;
  if (!p) statut = `<span class="statut aucun">Aucun planning</span>`;
  else if (p.statut === "brouillon") statut = `<span class="statut brouillon">● Pas encore envoyé à l'équipe</span>`;
  else if (p.statut === "modifie") statut = `<span class="statut modifie" title="${esc(chg.join("\n"))}">✎ Modifié depuis le dernier mail — ${nbChg} changement(s)</span>`;
  else statut = `<span class="statut envoye">✓ Envoyé à l'équipe</span>`;
  $("#statut").innerHTML = statut;

  $("#vide").hidden = !!p;
  $("#dd-proposer").style.display = p ? "" : "none";
  $("#dd-export").style.display = p ? "" : "none";
  $("#exp-xlsx").href = `/api/semaine/${e.semaine}/export.xlsx`;
  $("#exp-csv").href = `/api/semaine/${e.semaine}/export.csv`;
  $("#btn-envoyer").innerHTML = `✉ Mail à l'équipe${nbChg ? `<span class="compte">${nbChg}</span>` : ""}`;

  rendreGrille();
  rendreAlertes();
}

function rendreGrille() {
  const e = S.etat;
  let h = `<thead><tr><th class="nom-col">Équipier</th>`;
  for (const c of e.colonnes) {
    let sous;
    if (c.ferie) sous = `<span class="sous">Férié</span>`;
    else if (!e.planning) sous = `<span class="sous muted">${c.nb_dispo} dispo</span>`;
    else if (c.manque.length) sous = `<span class="sous manque">manque ${c.manque.join(" & ")}</span>`;
    else sous = `<span class="sous ok">✓ couvert</span>`;
    h += `<th class="${c.aujourdhui ? "auj" : ""} ${c.ferie ? "ferie-col" : ""}" title="${esc(c.ferie || "")}">${esc(c.court)}${sous}</th>`;
  }
  h += `<th class="compte" title="Créneaux cette semaine">Semaine</th>
        <th class="compte" title="SOC · BAL sur les ${e.semaines_historique} semaines précédentes">${e.semaines_historique} sem.</th></tr></thead><tbody>`;

  for (const nom of e.equipe) {
    const prefs = (e.preferences[nom] || []).map((p) => libellePref(p, true)).join(" · ");
    h += `<tr class="${e.planning ? "" : "vide-planning"}"><td class="nom">${esc(nom)}${prefs ? `<span class="pref">${esc(prefs)}</span>` : ""}</td>`;
    for (const c of e.colonnes) {
      const cel = e.cellules[nom][c.date];
      let txt = "";
      if (cel.etat === "SOC" || cel.etat === "BAL") txt = cel.etat;
      else if (cel.etat === "libre") txt = "+";
      else if (cel.etat === "absent") txt = esc(cel.motif) + (cel.source === "horoquartz" ? `<span class="tag" title="Importé de Horoquartz">HQ</span>` : "");
      else if (cel.etat === "off") txt = "—";
      else if (cel.etat === "ferie") txt = "férié";
      const conflit = cel.conflit ? `<span class="conflit" title="Attribué en ${cel.conflit} alors qu'indisponible">⚠ ${cel.conflit}</span>` : "";
      const lib = { SOC: "SOC", BAL: "BAL", libre: "libre", absent: `absent (${cel.motif || ""})`, off: "non travaillé", ferie: "férié" }[cel.etat];
      const focus = cel.etat === "ferie" ? "" : `tabindex="0" role="button" aria-haspopup="dialog"`;
      h += `<td class="case e-${cel.etat}" data-nom="${esc(nom)}" data-date="${c.date}" ${focus}
              aria-label="${esc(`${nom}, ${c.court} : ${lib}${cel.conflit ? ", attention : indisponible mais attribué" : ""}`)}"><div class="contenu">${txt}${conflit}</div></td>`;
    }
    const k = e.compteurs[nom], tot = k.S + k.B;
    h += `<td class="compte ${tot > e.max_semaine ? "trop" : ""}">${k.S} S · ${k.B} B</td>
          <td class="compte"><span class="h">${k.hS} · ${k.hB}</span></td></tr>`;
  }
  $("#grille").innerHTML = h + "</tbody>";
}

function rendreAlertes() {
  const e = S.etat;
  let h = "";
  const vides = {};
  for (const a of e.alertes) {
    const m = a.message.match(/^(.+) : aucun (SOC|BAL) attribué\.$/);
    if (m) { (vides[m[1]] ||= []).push(m[2]); continue; }
    h += `<div class="alerte ${a.niveau}">${a.niveau === "erreur" ? "⛔" : "⚠"} ${esc(a.message)}</div>`;
  }
  const jours = Object.entries(vides);
  if (jours.length) {
    h += `<div class="alerte erreur">⛔ Cases vides : ${jours.map(([j, r]) => `${esc(j)} (${r.join(" & ")})`).join(", ")}.</div>`;
  }
  if (trous()) {
    h += `<div class="alerte attention">Des cases sont vides alors que du monde est disponible.
          <button class="btn" data-completer>Compléter automatiquement</button></div>`;
  }
  if (e.planning && !e.alertes.length) {
    h += `<div class="alerte ok">✓ Tout est couvert, aucune règle enfreinte.</div>`;
  }
  $("#alertes").innerHTML = h;
}

// --------------------------------------------------------------------------
// Menu d'une case
// --------------------------------------------------------------------------
function ouvrirMenu(td, focusAbsence = false) {
  const nom = td.dataset.nom, date = td.dataset.date;
  const cel = S.etat.cellules[nom][date];
  if (cel.etat === "ferie") return;
  fermerMenu();
  S.menu = { nom, date };
  td.classList.add("actif");

  const col = S.etat.colonnes.find((c) => c.date === date);
  const jour = jourSemaine(date);
  const prefs = (S.etat.preferences[nom] || []).filter((p) => !p.jour || p.jour === jour);
  let h = `<div class="titre">${esc(nom)} · ${esc(col.court)}</div>`;
  const infos = prefs.map((p) => libellePref(p));
  if (cel.conflit) infos.unshift(`⚠ Attribué en ${cel.conflit} alors qu'indisponible`);
  if (infos.length) h += `<div class="info">${esc(infos.join(" · "))}</div>`;

  if (cel.etat === "absent") {
    const periode = cel.du === cel.au ? `le ${ddmm(cel.du)}` : `du ${ddmm(cel.du)} au ${ddmm(cel.au)}`;
    const hq = cel.source === "horoquartz"
      ? `<div class="info">Importé de Horoquartz : un prochain import peut le rétablir.</div>` : "";
    h += `<div class="info" style="color:var(--texte)">Absent(e) · <b>${esc(cel.motif)}</b> ${periode}</div>${hq}
          <div class="ligne-btn">
            <button class="btn" data-act="PRESENT">Présent(e) ce jour</button>
            ${cel.du !== cel.au ? `<button class="btn" data-act="PRESENT_TOUT">Supprimer l'absence</button>` : ""}
          </div>`;
  } else if (cel.etat === "off") {
    h += `<div class="info" style="color:var(--texte)">Jour non travaillé (temps partiel).<br>Modifiable dans 👥 Équipe.</div>`;
  } else {
    const cls = (r) => (cel.etat === r ? "courant" : "");
    h += `<div class="choix">
        <button class="c-SOC ${cls("SOC")}" data-act="SOC">SOC<kbd>S</kbd></button>
        <button class="c-BAL ${cls("BAL")}" data-act="BAL">BAL<kbd>B</kbd></button>
        <button class="${cls("libre")}" data-act="LIBRE" ${cel.etat === "libre" ? "disabled" : ""}>Libre<kbd>Suppr</kbd></button>
      </div>
      ${cel.etat === "SOC" || cel.etat === "BAL"
        ? `<button class="btn soudain" data-act="RATTRAPAGE">⚡ Indisponible — trouver un remplaçant</button>` : ""}
      <hr>
      <div class="absence">
        <label>Absent(e) — motif
          <select id="m-motif">${S.etat.motifs.map((m) => `<option>${esc(m)}</option>`).join("")}</select></label>
        <label>jusqu'au (inclus)
          <input type="date" id="m-fin" value="${date}" min="${date}"></label>
        <button class="btn" data-act="ABSENT">Marquer absent(e)<kbd style="margin-left:6px">A</kbd></button>
      </div>`;
  }
  const m = $("#menu-case");
  m.innerHTML = h;
  m.hidden = false;
  const r = td.getBoundingClientRect();
  const left = Math.min(r.left + window.scrollX, window.scrollX + document.documentElement.clientWidth - m.offsetWidth - 12);
  let top = r.bottom + window.scrollY + 6;
  if (r.bottom + m.offsetHeight + 12 > window.innerHeight) top = r.top + window.scrollY - m.offsetHeight - 6;
  m.style.left = `${Math.max(8, left)}px`;
  m.style.top = `${top}px`;
  if (focusAbsence) $("#m-motif")?.focus();
}

function fermerMenu() {
  S.menu = null;
  $("#menu-case").hidden = true;
  $$("td.case.actif").forEach((td) => td.classList.remove("actif"));
}

$("#menu-case").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-act]");
  if (!b || !S.menu) return;
  const { nom, date } = S.menu, act = b.dataset.act;
  if (act === "RATTRAPAGE") { fermerMenu(); return ouvrirRattrapage(nom, date); }
  if (act === "ABSENT") agir(nom, date, act, { motif: $("#m-motif").value, jusquau: $("#m-fin").value || date });
  else agir(nom, date, act);
});

// --------------------------------------------------------------------------
// Grille : souris & clavier
// --------------------------------------------------------------------------
$("#grille").addEventListener("click", (ev) => {
  const td = ev.target.closest("td.case");
  if (!td) return;
  if (S.menu && S.menu.nom === td.dataset.nom && S.menu.date === td.dataset.date) return fermerMenu();
  ouvrirMenu(td);
  ev.stopPropagation();
});
$("#grille").addEventListener("mouseover", (ev) => {
  const td = ev.target.closest("td.case");
  S.survol = td ? { nom: td.dataset.nom, date: td.dataset.date } : null;
});
$("#grille").addEventListener("mouseleave", () => { S.survol = null; });
// Clavier : Tab pour atteindre une case, flèches pour se déplacer, Entrée pour ouvrir son menu
$("#grille").addEventListener("focusin", (ev) => {
  const td = ev.target.closest("td.case");
  if (td) S.survol = { nom: td.dataset.nom, date: td.dataset.date };
});
$("#grille").addEventListener("keydown", (ev) => {
  const td = ev.target.closest("td.case");
  if (!td) return;
  if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ouvrirMenu(td); $("#menu-case button:not([disabled])")?.focus(); return; }
  const dirs = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] };
  if (!dirs[ev.key]) return;
  ev.preventDefault();
  ev.stopPropagation();
  const tr = td.parentElement, lignes = [...tr.parentElement.children];
  const i = lignes.indexOf(tr) + dirs[ev.key][0], j = td.cellIndex + dirs[ev.key][1];
  lignes[i]?.children[j]?.matches?.("td.case[tabindex]") && lignes[i].children[j].focus();
}, true);

document.addEventListener("keydown", (ev) => {
  const k = ev.key.toLowerCase();
  const modal = !$("#modale").hidden || !$("#panneau").hidden || !$("#modale-import").hidden || !$("#modale-ratt").hidden || !$("#modale-sekoia").hidden || !$("#panneau-idees").hidden;
  if (k === "escape") return fermerTout();
  if (modal || ev.target.matches("input, select, textarea") || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  if (!S.etat) return;
  if (!S.menu && ev.key === "ArrowLeft") return charger(S.etat.precedente);
  if (!S.menu && ev.key === "ArrowRight") return charger(S.etat.suivante);
  const cible = S.menu || S.survol;
  if (!cible) return;
  const cel = S.etat.cellules[cible.nom]?.[cible.date];
  if (!cel || ["ferie", "off"].includes(cel.etat)) return;
  const modifiable = ["libre", "SOC", "BAL"].includes(cel.etat);
  if ((k === "s" || k === "b") && modifiable) {
    ev.preventDefault();
    agir(cible.nom, cible.date, k === "s" ? "SOC" : "BAL");
  } else if (k === "delete" && (cel.etat === "SOC" || cel.etat === "BAL")) {
    ev.preventDefault();
    agir(cible.nom, cible.date, "LIBRE");
  } else if (k === "a" && modifiable) {
    ev.preventDefault();
    const td = $(`td.case[data-nom="${CSS.escape(cible.nom)}"][data-date="${cible.date}"]`);
    if (td) ouvrirMenu(td, true);
  }
});

document.addEventListener("click", (ev) => {
  if (!ev.target.closest("#menu-case") && !ev.target.closest("td.case")) fermerMenu();
  if (!ev.target.closest(".deroulant")) $$(".deroulant").forEach((d) => d.classList.remove("ouvert"));
});

function fermerTout() {
  if (!$("#panneau").hidden && S.equipeModifiee &&
      !confirm("Abandonner les modifications de l'équipe non enregistrées ?")) return;
  S.equipeModifiee = false;
  fermerMenu();
  $("#modale").hidden = true;
  $("#modale-import").hidden = true;
  $("#modale-ratt").hidden = true;
  $("#modale-sekoia").hidden = true;
  $("#panneau").hidden = true;
  $("#panneau-idees").hidden = true;
  $$(".deroulant").forEach((d) => d.classList.remove("ouvert"));
}

// --------------------------------------------------------------------------
// Barre d'actions
// --------------------------------------------------------------------------
$("#prec").onclick = () => charger(S.etat.precedente);
$("#suiv").onclick = () => charger(S.etat.suivante);
$("#raccourci-sem").onclick = (ev) => charger(ev.currentTarget.dataset.sid);
$("#btn-proposer-vide").onclick = () => proposer("tout");
$("#alertes").addEventListener("click", (ev) => { if (ev.target.closest("[data-completer]")) proposer("completer"); });

$$(".deroulant > .btn").forEach((b) => (b.onclick = (ev) => {
  const d = b.parentElement, ouvert = d.classList.contains("ouvert");
  $$(".deroulant").forEach((x) => x.classList.remove("ouvert"));
  d.classList.toggle("ouvert", !ouvert);
  ev.stopPropagation();
}));
$$("#dd-proposer [data-mode]").forEach((b) => (b.onclick = () => {
  $("#dd-proposer").classList.remove("ouvert");
  proposer(b.dataset.mode);
}));

// --------------------------------------------------------------------------
// Mail d'organisation à l'équipe
// --------------------------------------------------------------------------
const DIF = { portee: "semaine" };

async function apercuDiffusion() {
  try {
    const d = await api(`/api/semaine/${S.sid}/diffusion?portee=${DIF.portee}`);
    $$("#d-portee button").forEach((b) => b.classList.toggle("on", b.dataset.portee === DIF.portee));
    if (!$("#d-dest").dataset.touche) $("#d-dest").value = d.destinataires.join(", ");
    $("#d-dest-aide").hidden = !!$("#d-dest").value.trim();
    $("#d-mode").innerHTML = d.mode === "smtp"
      ? `<div class="note reel">Envoi réel par mail.</div>`
      : `<div class="note test">Mode test : aucun mail ne part réellement (il est conservé sur le serveur). Pour l'envoi réel : <code>messagerie.mode: smtp</code>.</div>`;
    const vides = DIF.portee === "semaine" && S.etat.planning
      ? S.etat.colonnes.filter((c) => !c.ferie && c.manque.length).map((c) => `${c.court} (${c.manque.join(" & ")})`)
      : [];
    const sansPlanning = DIF.portee === "semaine" && !S.etat.planning;
    $("#d-alerte").innerHTML = sansPlanning
      ? `<div class="alerte erreur">⛔ Pas encore de planning cette semaine : proposez-en un avant d'envoyer.</div>`
      : vides.length ? `<div class="alerte attention">⚠ Planning incomplet : ${vides.map(esc).join(", ")}.</div>` : "";
    $("#confirmer-envoi").disabled = sansPlanning;
    $("#confirmer-envoi").textContent = vides.length ? "Envoyer quand même" : "Envoyer";
    $("#d-sujet").textContent = d.sujet;
    $("#d-apercu").srcdoc = `<!doctype html><meta charset="utf-8"><body style="margin:12px;background:#fff">${d.html}</body>`;
  } catch (e) { toast(e.message, { erreur: true }); }
}

$("#btn-envoyer").onclick = () => {
  DIF.portee = "semaine";
  $("#d-semaine").textContent = `Semaine ${S.etat.numero}`;
  $("#d-mois").textContent = `Mois de ${S.etat.mois}`;
  delete $("#d-dest").dataset.touche;
  $("#modale").hidden = false;
  apercuDiffusion();
};
$("#d-portee").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-portee]");
  if (b) { DIF.portee = b.dataset.portee; apercuDiffusion(); }
});
$("#d-dest").addEventListener("input", (ev) => {
  ev.target.dataset.touche = "1";
  $("#d-dest-aide").hidden = !!ev.target.value.trim();
});
$("#confirmer-envoi").onclick = async () => {
  const b = $("#confirmer-envoi");
  b.disabled = true;
  try {
    const d = await api(`/api/semaine/${S.sid}/diffusion`, {
      method: "POST", body: { portee: DIF.portee, destinataires: $("#d-dest").value },
    });
    S.etat = d.etat;
    fermerTout();
    rendre();
    toast(d.message);
  } catch (e) { toast(e.message, { erreur: true }); }
  b.disabled = false;
};

// --------------------------------------------------------------------------
// Indisponibilité soudaine (rattrapage)
// --------------------------------------------------------------------------
const RAT = { apercu: null, minuteur: null };
const aujourdhuiIso = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);

function ouvrirRattrapage(nom = null, date = null) {
  $("#r-nom").innerHTML = `<option value="">Choisir…</option>` +
    S.etat.equipe.map((n) => `<option ${n === nom ? "selected" : ""}>${esc(n)}</option>`).join("");
  $("#r-motif").innerHTML = ["Imprévu", ...S.etat.motifs.filter((m) => m !== "Imprévu")]
    .map((m) => `<option>${esc(m)}</option>`).join("");
  $("#r-du").value = date || aujourdhuiIso();
  $("#r-au").value = date || aujourdhuiIso();
  $("#r-resultat").innerHTML = "";
  $("#modale-ratt").hidden = false;
  apercuRattrapage();
}

function paramsRatt() {
  if ($("#r-au").value < $("#r-du").value) $("#r-au").value = $("#r-du").value;
  return { nom: $("#r-nom").value, du: $("#r-du").value, au: $("#r-au").value, motif: $("#r-motif").value };
}

async function apercuRattrapage() {
  $("#confirmer-ratt").disabled = !$("#r-nom").value;
  if (!$("#r-nom").value) {
    $("#r-resultat").innerHTML = `<p class="aide">Choisissez la personne indisponible.</p>`;
    $("#r-prevenir-ligne").hidden = true;
    return;
  }
  try {
    const a = await api("/api/rattrapage/apercu", { method: "POST", body: paramsRatt() });
    RAT.apercu = a;
    let h = "";
    if (a.remplacements.length) {
      h += `<p><b>${a.remplacements.length} créneau(x) à remplacer</b> — remplaçant proposé (modifiable) :</p>`;
      for (const r of a.remplacements) {
        const opts = r.options.map((o) =>
          `<option value="${esc(o.nom)}" ${o.nom === r.propose ? "selected" : ""}>${esc(o.nom)} · ${o.charge} créneau(x) cette semaine</option>`).join("");
        h += `<div class="rempl"><span>${esc(r.jour)}</span><i class="pastille ${r.role.toLowerCase()}">${r.role}</i>
          <select data-cle="${r.date}|${r.role}">${opts}<option value="">— laisser vide —</option></select></div>`;
      }
    } else {
      h += `<div class="note reel">Aucun créneau de ${esc(a.nom)} ${esc(a.periode)} : l'absence sera simplement enregistrée.</div>`;
    }
    if (a.sans_planning.length) {
      h += `<p class="aide">Pas encore de planning pour ${a.sans_planning.map(esc).join(", ")} : l'absence sera prise en compte à la génération.</p>`;
    }
    $("#r-resultat").innerHTML = h;
    $("#r-prevenir-ligne").hidden = !a.remplacements.length;
  } catch (e) {
    $("#r-resultat").innerHTML = `<div class="alerte erreur">${esc(e.message)}</div>`;
    $("#confirmer-ratt").disabled = true;
  }
}

$("#btn-ratt").onclick = () => ouvrirRattrapage();
["#r-nom", "#r-du", "#r-au"].forEach((id) => $(id).addEventListener("change", () => {
  clearTimeout(RAT.minuteur);
  RAT.minuteur = setTimeout(apercuRattrapage, 150);
}));
$("#confirmer-ratt").onclick = async () => {
  const choix = {};
  $$("#r-resultat select[data-cle]").forEach((s) => { choix[s.dataset.cle] = s.value || null; });
  try {
    const d = await api("/api/rattrapage/appliquer", {
      method: "POST", body: { ...paramsRatt(), choix, prevenir: $("#r-prevenir").checked },
    });
    fermerTout();
    await charger(S.sid);
    toast(d.message);
  } catch (e) { toast(e.message, { erreur: true }); }
};

$$("[data-fermer]").forEach((b) => (b.onclick = fermerTout));
$("#modale").addEventListener("click", (ev) => { if (ev.target.id === "modale") fermerTout(); });
$("#modale-ratt").addEventListener("click", (ev) => { if (ev.target.id === "modale-ratt") fermerTout(); });
$("#modale-sekoia").addEventListener("click", (ev) => { if (ev.target.id === "modale-sekoia") fermerTout(); });

// --------------------------------------------------------------------------
// Export Sekoia
// --------------------------------------------------------------------------
const SEK = { portee: "semaine" };

async function apercuSekoia() {
  $$("#s-portee button").forEach((b) => b.classList.toggle("on", b.dataset.portee === SEK.portee));
  const q = `portee=${SEK.portee}`;
  $("#s-json").href = `/api/semaine/${S.sid}/sekoia.json?${q}`;
  $("#s-csv").href = `/api/semaine/${S.sid}/sekoia.csv?${q}`;
  try {
    const d = await api(`/api/semaine/${S.sid}/sekoia?${q}`);
    let h = `<p class="muted">${esc(d.periode)} · fichier <code>${esc(d.fichier)}</code>.
      Les playbooks Sekoia lisent ces informations en direct par l'API : ce fichier sert de contrôle ou d'archive.</p>`;
    for (const m of d.manques) h += `<div class="note test">⚠ ${esc(m)}</div>`;
    if (!d.manques.length) h += `<div class="note reel">✓ Complet : chaque jour a son SOC avec un identifiant Sekoia.</div>`;
    h += `<div class="tab-sekoia"><table><tr><th>Jour</th><th>SOC</th><th>BAL</th><th>Absents</th></tr>`;
    for (const j of d.jours) {
      const jour = `${JOURS[(new Date(j.date + "T12:00:00").getDay() + 6) % 7].slice(0, 3)}. ${ddmm(j.date)}`;
      if (j.statut === "ferie") h += `<tr class="gris"><td>${jour}</td><td colspan="3">Férié (${esc(j.ferie)})</td></tr>`;
      else if (j.statut === "non_planifie") h += `<tr class="gris"><td>${jour}</td><td colspan="2">non planifié</td><td>${esc(j.absents.join(", "))}</td></tr>`;
      else h += `<tr><td>${jour}</td><td><b>${esc(j.soc || "⚠ —")}</b></td><td>${esc(j.bal || "—")}</td><td>${esc(j.absents.join(", "))}</td></tr>`;
    }
    $("#s-corps").innerHTML = h + "</table></div>";
  } catch (e) { toast(e.message, { erreur: true }); }
}

$("#exp-sekoia").onclick = () => {
  $("#dd-export").classList.remove("ouvert");
  SEK.portee = "semaine";
  $("#s-semaine").textContent = `Semaine ${S.etat.numero}`;
  $("#s-mois").textContent = `Mois de ${S.etat.mois}`;
  $("#modale-sekoia").hidden = false;
  apercuSekoia();
};
$("#s-portee").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-portee]");
  if (b) { SEK.portee = b.dataset.portee; apercuSekoia(); }
});

// --------------------------------------------------------------------------
// Panneau équipe
// --------------------------------------------------------------------------
$("#btn-equipe").onclick = async () => {
  try {
    const d = await api("/api/equipe");
    S.equipe = d.membres.map((m) => ({ ...m, ancien_nom: m.nom }));  // pour reporter un renommage
    S.equipeModifiee = false;
    rendreEquipe();
    $("#panneau").hidden = false;
  } catch (e) { toast(e.message, { erreur: true }); }
};

function rendreEquipe() {
  $("#liste-membres").innerHTML = S.equipe.map((m, i) => `
    <div class="membre ${m.actif ? "" : "inactif"}" data-i="${i}">
      <div class="l1">
        <input data-k="nom" value="${esc(m.nom)}" placeholder="Prénom Nom" aria-label="Nom affiché">
        <label class="bascule"><input type="checkbox" data-k="actif" ${m.actif ? "checked" : ""}> Actif</label>
        <button class="btn icone" data-suppr title="Supprimer" aria-label="Supprimer ${esc(m.nom)}">🗑</button>
      </div>
      <label class="champ-mini">Email<input data-k="email" type="email" value="${esc(m.email)}" placeholder="adresse@mail.fr"></label>
      <label class="champ-mini">Nom dans Horoquartz <span class="muted">(si différent)</span>
        <input data-k="horoquartz" value="${esc(m.horoquartz || "")}" placeholder="ex. DUPONT JEAN"></label>
      <label class="champ-mini">Identifiant Sekoia <span class="muted">(UUID de l'utilisateur, pour l'attribution des alertes)</span>
        <input data-k="sekoia_id" value="${esc(m.sekoia_id || "")}" placeholder="ex. 3f2b8c1e-0000-4000-8000-000000000000"
               pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"></label>
      <div class="sous-titre">Jours non travaillés (temps partiel)</div>
      <div class="jours">${JOURS.map((j, k) =>
        `<button data-jour="${j}" class="${m.jours_off.includes(j) ? "on" : ""}" title="${j}">${JOURS_COURTS[k]}</button>`).join("")}</div>
      <div class="sous-titre">Préférences</div>
      <div class="prefs">${m.preferences.map((p, k) =>
        `<span class="chip ${p.type}">${esc(libellePref(p))}<button data-supp-pref="${k}" title="Retirer">✕</button></span>`).join("")
        || `<span class="muted petit">Aucune</span>`}</div>
      <div class="ajout-pref">
        <select data-np="type"><option value="prefere">Préfère</option><option value="evite">Évite</option></select>
        <select data-np="role"><option value="">tout rôle</option><option>SOC</option><option>BAL</option></select>
        <select data-np="jour"><option value="">tous jours</option>${JOURS.map((j) => `<option>${j}</option>`).join("")}</select>
        <button class="btn" data-ajout-pref>+</button>
      </div>
    </div>`).join("");
}

$("#liste-membres").addEventListener("input", (ev) => {
  const k = ev.target.dataset.k;
  if (!k) return;
  const m = S.equipe[ev.target.closest(".membre").dataset.i];
  m[k] = k === "actif" ? ev.target.checked : ev.target.value;
  S.equipeModifiee = true;
  if (k === "actif") ev.target.closest(".membre").classList.toggle("inactif", !m.actif);
});
$("#liste-membres").addEventListener("click", (ev) => {
  const carte = ev.target.closest(".membre");
  if (!carte) return;
  const m = S.equipe[carte.dataset.i];
  const b = ev.target.closest("button");
  if (!b) return;
  if (b.dataset.jour) {
    const j = b.dataset.jour;
    m.jours_off = m.jours_off.includes(j) ? m.jours_off.filter((x) => x !== j) : [...m.jours_off, j];
  } else if (b.dataset.suppPref !== undefined) {
    m.preferences.splice(+b.dataset.suppPref, 1);
  } else if (b.hasAttribute("data-ajout-pref")) {
    const v = (n) => $(`[data-np="${n}"]`, carte).value || null;
    m.preferences.push({ type: v("type"), role: v("role"), jour: v("jour") });
  } else if (b.hasAttribute("data-suppr")) {
    if (m.nom && !confirm(`Supprimer ${m.nom} ? (Pour un départ, préférez décocher « Actif ».)`)) return;
    S.equipe.splice(+carte.dataset.i, 1);
  } else return;
  S.equipeModifiee = true;
  rendreEquipe();
});
$("#ajout-membre").onclick = () => {
  S.equipe.push({ nom: "", email: "", actif: true, jours_off: [], preferences: [] });
  S.equipeModifiee = true;
  rendreEquipe();
  $$("#liste-membres .membre input[data-k=nom]").at(-1).focus();
};
$("#sauver-equipe").onclick = async () => {
  try {
    const d = await api("/api/equipe", { method: "PUT", body: { membres: S.equipe } });
    S.equipeModifiee = false;
    $("#panneau").hidden = true;
    toast(d.message, d.liberes.length ? { actions: [{ label: "Compléter les trous", fn: () => proposer("completer") }] } : {});
    charger(S.sid);
  } catch (e) { toast(e.message, { erreur: true }); }
};

// --------------------------------------------------------------------------
// Boîte à idées
// --------------------------------------------------------------------------
const IDEES = { donnees: null, filtre: "ouvertes" };
const TERMINES = ["fait", "refuse"];
const dateCourte = (iso) => new Date(iso).toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" });

async function idees(url = "/api/idees", options) {
  try {
    const d = await api(url, options);
    IDEES.donnees = d;
    rendreIdees();
    if (d.message) toast(d.message);
    return true;
  } catch (e) { toast(e.message, { erreur: true }); return false; }
}

$("#btn-idees").onclick = async () => {
  fermerTout();
  if (await idees()) {
    $("#i-cat").innerHTML = Object.entries(IDEES.donnees.categories)
      .map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    $("#panneau-idees").hidden = false;
    $("#i-titre").focus();
  }
};

function rendreIdees() {
  const { idees: liste, categories, statuts } = IDEES.donnees;
  const f = IDEES.filtre;
  const vues = liste.filter((i) => f === "toutes" || (f === "terminees") === TERMINES.includes(i.statut));
  $$("#i-filtre button").forEach((b) => b.classList.toggle("on", b.dataset.filtre === f));
  $("#liste-idees").innerHTML = vues.map((i) => `
    <div class="idee statut-${i.statut}" data-id="${i.id}">
      <button class="vote ${i.ai_vote ? "on" : ""}" data-vote title="${i.ai_vote ? "Retirer mon vote" : "Je soutiens"}">
        👍<b>${i.nb_votes}</b></button>
      <div class="idee-corps">
        <div class="idee-titre">${esc(i.titre)}</div>
        <div class="idee-meta"><span class="chip">${esc(categories[i.categorie] || i.categorie)}</span>
          ${esc(i.auteur)} · ${dateCourte(i.cree_le)}</div>
        ${i.description ? `<div class="idee-desc">${esc(i.description)}</div>` : ""}
        ${i.reponse ? `<div class="idee-reponse"><b>Réponse :</b> ${esc(i.reponse)}</div>` : ""}
        <div class="idee-actions">
          <select data-statut>${Object.entries(statuts).map(([k, v]) =>
            `<option value="${k}" ${k === i.statut ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
          <button class="btn lien" data-repondre>${i.reponse ? "Modifier la réponse" : "Répondre"}</button>
          ${i.a_moi ? `<button class="btn lien danger" data-suppr>Supprimer</button>` : ""}
        </div>
      </div>
    </div>`).join("") || `<p class="muted petit vide-idees">Rien ici pour l'instant.</p>`;
}

$("#f-idee").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const ok = await idees("/api/idees", { method: "POST", body: {
    titre: $("#i-titre").value, description: $("#i-desc").value, categorie: $("#i-cat").value } });
  if (ok) { $("#f-idee").reset(); IDEES.filtre = "ouvertes"; rendreIdees(); }
});
$("#i-filtre").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-filtre]");
  if (b) { IDEES.filtre = b.dataset.filtre; rendreIdees(); }
});
$("#liste-idees").addEventListener("click", (ev) => {
  const carte = ev.target.closest(".idee");
  if (!carte) return;
  const id = carte.dataset.id;
  const i = IDEES.donnees.idees.find((x) => String(x.id) === id);
  if (ev.target.closest("[data-vote]")) idees(`/api/idees/${id}/vote`, { method: "POST" });
  else if (ev.target.closest("[data-suppr]")) {
    if (confirm(`Supprimer « ${i.titre} » ?`)) idees(`/api/idees/${id}`, { method: "DELETE" });
  } else if (ev.target.closest("[data-repondre]")) {
    const r = prompt("Réponse (vide pour effacer) :", i.reponse || "");
    if (r !== null) idees(`/api/idees/${id}`, { method: "PUT", body: { reponse: r } });
  }
});
$("#liste-idees").addEventListener("change", (ev) => {
  if (!ev.target.matches("[data-statut]")) return;
  idees(`/api/idees/${ev.target.closest(".idee").dataset.id}`, { method: "PUT", body: { statut: ev.target.value } });
});

// --------------------------------------------------------------------------
// Toast
// --------------------------------------------------------------------------
let minuteur;
function toast(msg, { erreur = false, action = null, actions = [] } = {}) {
  const t = $("#toast");
  if (action) actions = [...actions, action];
  t.className = `toast ${erreur ? "erreur" : ""}`;
  t.setAttribute("role", erreur ? "alert" : "status");
  t.innerHTML = `<span>${esc(msg)}</span>`;
  for (const a of actions) {
    const b = document.createElement("button");
    b.textContent = a.label;
    b.onclick = () => { t.hidden = true; a.fn(); };
    t.appendChild(b);
  }
  const x = document.createElement("button");
  x.className = "fermer";
  x.textContent = "✕";
  x.setAttribute("aria-label", "Fermer le message");
  x.onclick = () => (t.hidden = true);
  t.appendChild(x);
  t.hidden = false;
  clearTimeout(minuteur);
  // Les erreurs restent affichées jusqu'à leur fermeture ; « Annuler » reste disponible 10 s
  if (!erreur) minuteur = setTimeout(() => (t.hidden = true), actions.length ? 10000 : 5000);
}

// --------------------------------------------------------------------------
// --------------------------------------------------------------------------
// Import Horoquartz
// --------------------------------------------------------------------------
const IMP = { jeton: null };

function ouvrirImport() {
  IMP.jeton = null;
  $("#confirmer-import").hidden = true;
  $("#import-corps").innerHTML = `
    <div class="zone-depot" id="zone-depot">
      <b>Glissez ici le PDF exporté de Horoquartz</b><br>ou cliquez pour choisir le fichier
    </div>
    <div class="aide">Dans eTemptation : <b>Planning d'équipe</b> → mois voulu → <b>Imprimer</b> (PDF).
      Les absences importées remplacent celles d'un import précédent sur la même période ;
      les absences saisies à la main ne sont pas touchées.</div>`;
  $("#modale-import").hidden = false;
}

async function analyserImport(fichier) {
  if (!fichier) return;
  if (!/\.pdf$/i.test(fichier.name)) return toast("Il faut le fichier PDF exporté de Horoquartz.", { erreur: true });
  $("#modale-import").hidden = false;
  $("#import-corps").innerHTML = `<p class="muted">Lecture de « ${esc(fichier.name)} »…</p>`;
  const fd = new FormData();
  fd.append("fichier", fichier);
  try {
    const r = await fetch("/api/horoquartz/analyser", {
      method: "POST", body: fd, headers: { "X-Requested-With": "OrgaSSI" },
    });
    if (r.status === 401) { location.replace("/login"); return; }
    const d = await r.json();
    if (!r.ok) throw new Error(d.erreur || `Erreur ${r.status}`);
    IMP.jeton = d.jeton;
    rendreApercu(d.apercu);
  } catch (e) {
    ouvrirImport();
    toast(e.message, { erreur: true });
  }
}

function rendreApercu(a) {
  let h = `<p class="muted">Export ${a.imprime_par ? `de <b>${esc(a.imprime_par)}</b> ` : ""}· ${esc(a.periode)}</p>`;
  if (a.changements.length) {
    h += `<p><b>${a.nb_changements} changement(s)</b> sur les jours ouvrés :</p>`;
    for (const c of a.changements) {
      h += `<div class="chgt"><div class="qui">${esc(c.nom)}</div>
        ${c.ajouts.map((x) => `<span class="plus">+ absent ${esc(x)}</span>`).join("")}
        ${c.retraits.map((x) => `<span class="moins">− de retour ${esc(x)}</span>`).join("")}</div>`;
    }
  } else if (!a.non_reconnus.length) {
    h += `<div class="note reel">✓ Aucun changement : OrgaSSI est déjà à jour avec Horoquartz.</div>`;
  }
  if (a.non_reconnus.length) {
    h += `<div class="note test">⚠ Pas trouvé dans l'équipe : <b>${a.non_reconnus.map(esc).join(", ")}</b>.<br>
      Leurs absences ne seront importées que si vous les ajoutez, ou si vous renseignez leur nom Horoquartz dans 👥 Équipe.
      <label class="case-a-cocher"><input type="checkbox" id="ajout-non-reconnus"> Ajouter ces personnes à l'équipe</label></div>`;
  }
  for (const c of a.conflits) h += `<div class="alerte erreur" style="margin:6px 0">⛔ ${esc(c)}</div>`;
  if (a.a_verifier.length) h += `<p class="aide">Ignoré : ${a.a_verifier.map(esc).join(" · ")}.</p>`;
  if (a.disponibles.length) {
    h += `<p class="aide">Considérés comme <b>disponibles</b> (pas d'absence) : ${a.disponibles.map(esc).join(", ")}.</p>`;
  }
  $("#import-corps").innerHTML = h;
  const b = $("#confirmer-import");
  b.hidden = !(a.changements.length || a.non_reconnus.length);
  b.textContent = a.changements.length ? `Appliquer (${a.nb_changements})` : "Appliquer";
}

$("#btn-import").onclick = ouvrirImport;
$("#import-corps").addEventListener("click", (ev) => { if (ev.target.closest("#zone-depot")) $("#fichier-import").click(); });
$("#fichier-import").addEventListener("change", (ev) => { analyserImport(ev.target.files[0]); ev.target.value = ""; });
$("#modale-import").addEventListener("click", (ev) => { if (ev.target.id === "modale-import") fermerTout(); });
$("#confirmer-import").onclick = async () => {
  try {
    const d = await api("/api/horoquartz/appliquer", {
      method: "POST", body: { jeton: IMP.jeton, ajouter_non_reconnus: !!$("#ajout-non-reconnus")?.checked },
    });
    fermerTout();
    await charger(S.sid);
    const actions = [ANNULER];
    if (d.liberes.length) actions.push({ label: "Compléter les trous", fn: () => proposer("completer") });
    toast(d.message, { actions });
  } catch (e) { toast(e.message, { erreur: true }); }
};

// Glisser-déposer du PDF n'importe où sur la page
let profondeur = 0;
const avecFichier = (ev) => [...(ev.dataTransfer?.types || [])].includes("Files");
document.addEventListener("dragenter", (ev) => { if (avecFichier(ev)) { profondeur++; $("#depot").hidden = false; } });
document.addEventListener("dragleave", (ev) => { if (avecFichier(ev) && --profondeur <= 0) { profondeur = 0; $("#depot").hidden = true; } });
document.addEventListener("dragover", (ev) => { if (avecFichier(ev)) ev.preventDefault(); });
document.addEventListener("drop", (ev) => {
  if (!avecFichier(ev)) return;
  ev.preventDefault();
  profondeur = 0;
  $("#depot").hidden = true;
  analyserImport(ev.dataTransfer.files[0]);
});

// --------------------------------------------------------------------------
// Session
// --------------------------------------------------------------------------
api("/api/moi").then((d) => { $("#moi").textContent = d.utilisateur || ""; }).catch(() => {});
$("#btn-logout").onclick = async () => {
  await api("/logout", { method: "POST" }).catch(() => {});
  location.replace("/login");
};

// --------------------------------------------------------------------------
charger(location.hash.slice(1) || "prochaine");
window.addEventListener("hashchange", () => {
  const sid = location.hash.slice(1);
  if (sid && sid !== S.sid) charger(sid);
});
