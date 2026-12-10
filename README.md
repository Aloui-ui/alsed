# ALSED. — édition indépendante

**Version autonome et portable** de l'application ALSED., réalisée en dehors de l'infrastructure AppDeploy. Elle se lance avec **Python 3.13 + SQLite**, sans dépendance Python externe, ou avec **Docker**. Le code est fourni et modifiable.

> **Important :** ce paquet est une **nouvelle implémentation autonome**, pas un export intégral du projet AppDeploy. Elle ne contient **aucune donnée personnelle existante**. L’ancien site reste inchangé. La migration des données et des comptes doit être effectuée explicitement avant une bascule de production.

## Ce qui fonctionne

- Interface responsive sombre, accents cyan et orange néon, marque **ALSED.** uniquement.
- Connexion/déconnexion avec **bouton Déconnexion visible sur mobile et dans les réglages**.
- Création du premier compte propriétaire avec une clé d'installation côté serveur.
- Possibilité d'inviter d'autres comptes (codes privés valables 7 jours ; aucun envoi d'e-mail automatique).
- Données isolées par compte : repas, calories/macros, eau, créatine, caféine, sommeil, poids.
- Historique : ajout, modification, suppression des entrées.
- Photos de repas enregistrées en stockage privé et accessibles seulement par le propriétaire connecté.
- Tableau de bord : neuf indicateurs cliquables (calories, protéines, glucides, lipides, caféine, eau, créatine, sommeil, poids).
- **Muscles & Repos :** sélection des muscles, jour de repos, durée, intensité, notes, calendrier, modification et suppression.
- Bilans **jour / semaine / mois / année** : journées actives, repos, durée, muscles distincts, graphiques et historique.
- Import de journaux JSON compatibles AppDeploy, sauvegarde JSON exportable, base SQLite persistante.
- Manifest web et icône pour installation manuelle sur iPhone (aucun bandeau « Installer sur iPhone »).

**Fonctions non encore équivalentes à l'ancien ALSED. :** reconnaissance des photos par IA, authentification AppDeploy, stockage AppDeploy et son historique, comptes existants, administration des invitations par e-mail, éventuels médias/programmes originaux. La prise de photo et l'enregistrement manuel fonctionnent ; **pas d'analyse IA automatique**. L'application doit être testée et sécurisée pour l'hébergement choisi avant toute ouverture publique.

## Lancer en local avec Python

```bash
cd ALSED-independent
python -c "import secrets; print(secrets.token_urlsafe(36))"
# Copie le résultat dans la variable ALSED_SETUP_TOKEN, sans le publier
export ALSED_SETUP_TOKEN='UNE_VRAIE_CLE_ALEATOIRE_DE_PLUS_DE_20_CARACTERES'
python server.py
```

Ouvre **http://localhost:8080**. Au premier lancement, utilise l'e-mail et le mot de passe que tu choisis, ainsi que la clé `ALSED_SETUP_TOKEN` définie sur le serveur. Après la création du compte propriétaire, il n'est plus possible d'initialiser un deuxième propriétaire.

Les données seront stockées dans `./data/`. **Ne supprime pas ce dossier.**

## Docker

```bash
cp .env.example .env
# Remplacer la valeur ALSED_SETUP_TOKEN par une valeur secrète générée
# Ne jamais publier .env dans Git

docker compose up --build -d
```

Le serveur écoute sur `127.0.0.1:8080`. Le volume Docker `alsed_private_data` conserve les données après redémarrage ou mise à jour du conteneur. **Ne supprime pas les volumes Docker.**

Pour le rendre accessible sur Internet, utiliser un **hébergeur prenant en charge Docker et les volumes persistants**, un proxy HTTPS, des sauvegardes chiffrées, des restrictions de réseau et de bonnes pratiques d'exploitation. Ne pas exposer directement le port Python sur Internet sans proxy et protections appropriés. Configurer `ALSED_FORCE_SECURE_COOKIE=1` derrière HTTPS.

## Domaine alsed.com

Ce paquet n'achète ni n'active `alsed.com`. Il faut d'abord posséder ce domaine et avoir accès à son DNS.

Pour un VPS, installer un proxy HTTPS tel que **Caddy** et configurer le domaine selon `Caddyfile.example` :

1. Pointer les enregistrements DNS du domaine vers l'IP de ton **nouvel hébergement**, et pas vers AppDeploy.
2. Mettre à jour `alsed.com` dans le fichier de configuration du proxy.
3. Laisser le serveur sur une interface privée et terminer HTTPS dans le proxy.
4. Activer les cookies sécurisés et les sauvegardes, puis vérifier les comptes et données **avant** de changer l'adresse utilisée au quotidien.

## Migration depuis l'ALSED. existant

**Ne supprime pas ton compte ni l'application AppDeploy.**

Ce que nous avons pu lire dans le code AppDeploy : l'ancien backend expose `/api/data` (entrées + objectifs) et `/api/history` (historique paginé). L'authentification est propre à AppDeploy ; la nouvelle version ne peut donc pas accéder directement à ces données privées.

Approche prudente :

1. Ouvrir l'ancien ALSED. avec ton compte et récupérer **une copie JSON de tes propres entrées et objectifs** via un export propriétaire ou un mécanisme d'export autorisé. Le fichier attendu ressemble à :

   ```json
   {
     "entries": [
       {"id":"exemple1", "kind":"meal", "day":"2026-12-10", "label":"Repas", "calories":650, "protein":36}
     ],
     "profile": {"calories":2900, "protein":150}
   }
   ```

2. Vérifier la liste de toutes les journées et la présence des anciennes données : `/api/data` peut être limité aux **100 dernières entrées** ; pour un export complet, il faut paginer `/api/history` en conservant toutes les pages. Ne pas considérer une seule réponse comme un export exhaustif.
3. Transférer le fichier **localement et de façon privée** vers la nouvelle application depuis **Réglages → Importer l'ancien suivi**. Il n'y a pas d'import automatique non autorisé.
4. Vérifier les totaux et corriger les éventuels doublons ou entrées manquantes. Les imports répétés d'un même fichier avec les mêmes identifiants sont dédupliqués.
5. **Photos :** les URLs signées et chemins privés AppDeploy ne sont pas inclus dans les nouvelles photos. Il faut récupérer chaque fichier image avec l'autorisation du propriétaire avant de le rattacher. Ne pas publier les anciennes URLs signées.
6. **Comptes et mots de passe :** ils ne sont pas migrés : chaque utilisateur doit créer son nouveau compte avec invitation du propriétaire. Ne pas essayer de copier des sessions ou des mots de passe AppDeploy.
7. Conserver l'ancien ALSED. tant que les profils, journaux et photos nécessaires n'ont pas été vérifiés. Ne basculer le domaine qu'après tests.

### Sauvegardes sur la nouvelle version

- Dans **Réglages → Exporter les données JSON**, chaque utilisateur peut télécharger ses journaux, ses objectifs et ses entraînements. **Les photos ne sont pas incorporées dans le JSON.**
- L'administrateur du serveur doit effectuer une sauvegarde cohérente de **la base SQLite et des fichiers `data/photos/`**, stockée dans un emplacement chiffré et hors du serveur.
- Restaurer et tester les sauvegardes périodiquement.

## Sécurité / limites connues

- Mots de passe traités par **scrypt** avec sel aléatoire ; cookies `HttpOnly`, `SameSite=Lax` et option `Secure` si HTTPS configuré.
- Les données et photos sont isolées par compte. Routes d'écriture avec contrôle d'origine et en-tête spécifique.
- Pas d'identifiants prédéfinis ni de clé de configuration codée dans le projet.
- Cette version autonome est un **socle fonctionnel**, pas un audit de sécurité ni une garantie de conformité réglementaire. Avant un usage public ou une commercialisation, ajouter un reverse proxy, une limitation robuste des tentatives de connexion, une politique d'accès, supervision, sauvegarde, chiffrement et tests de sécurité.
- **L'hébergement et l'activation du domaine ne sont pas effectués par le fichier ZIP** ; un compte auprès d'un fournisseur d'hébergement et l'accès DNS sont nécessaires.

## Tests

```bash
python -m unittest discover -s tests -v
```

Cinq tests backend vérifient l'installation du propriétaire, la connexion, le CSRF, la modification et suppression des entrées, la programmation des muscles/repos, l'import idempotent et la déconnexion. Les tests fonctionnels **dans Safari sur un véritable iPhone** doivent encore être réalisés avant la mise en production.

## Structure

```
server.py               # API Python avec SQLite + authentification
public/index.html       # App web
public/app.js           # Interface interactive (sans build JavaScript)
public/style.css        # Thème responsive cyan / orange
public/manifest.webmanifest et icon.svg
Dockerfile, compose.yaml, .env.example
Caddyfile.example
scripts/                  # Instructions et utilitaires
 tests/                   # Tests de base
```