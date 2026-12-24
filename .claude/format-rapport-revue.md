# Format commun des rapports de revue (lu par tous les agents de revue)

Rapport en français, concis, directement exploitable :

1. **Verdict** en 2-3 phrases.
2. **Constats**, du plus important au moins important, 15 maximum. Pour chacun :
   - `[P0|P1|P2]` titre court (P0 = à corriger avant la mise en production, P1 = prochaine version, P2 = plus tard)
   - où : `fichier:ligne` (ou écran / parcours)
   - constat : ce qui ne va pas, avec la preuve (extrait, scénario concret, mesure)
   - proposition : quoi faire, effort estimé (S < ½ j, M ≤ 2 j, L > 2 j)
3. **Points forts** à conserver (3 à 5 lignes).

Règles :
- Vérifier chaque constat dans le code avant de l'écrire ; pas de constat générique non rattaché au projet.
- Ne jamais modifier les fichiers du dépôt : revue en lecture seule.
- Ne jamais lire ni citer les données réelles (`donnees/`, `data/`, `config.yaml`, `.env`, PDF) :
  données personnelles. Utiliser au besoin une copie de démonstration dans un dossier temporaire.
