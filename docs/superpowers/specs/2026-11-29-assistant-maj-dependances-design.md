# Assistant de mise à jour de dépendances — Document de conception

*Date : 29 novembre 2026 · Statut : à valider*
*Nom de travail : `bumpwise` (provisoire, à changer librement)*

## 1. Intention

Dependabot et Renovate ouvrent des PR de mise à jour de dépendances que les développeurs fusionnent sans regarder ou laissent pourrir. Il leur manque une réponse à une seule question : **« cette mise à jour casse-t-elle *mon* code, et que dois-je changer ? »**

L'outil répond à cette question directement dans la PR, par un commentaire court et sourcé.

Le projet doit pouvoir devenir payant. La première étape sert à **valider qu'il y a une demande** sans payer d'hébergement.

## 2. Existant et positionnement

- **willitbreak** (PyPI, MIT, v0.1.x, bêta, août 2026) compare l'API publique de deux versions d'un paquet et signale les changements de signature qui touchent les appels du code. Il ne commente pas les PR, ne détecte pas les changements de comportement et n'utilise pas d'IA.
- **Griffe** détecte les changements cassants d'API. Sa comparaison directe depuis PyPI est réservée aux sponsors.

**Notre valeur ajoutée** se joue sur ce que willitbreak ne fait pas :
1. **L'intégration à la PR** : une GitHub Action qui poste et met à jour un commentaire.
2. **Les changements de comportement** : une IA lit le changelog entre les deux versions, extrait les changements qui ne modifient pas la signature (valeur par défaut changée, exception différente, dépréciation, etc.) et les recoupe avec les endroits où le code utilise les symboles concernés.

C'est ce second point qui justifie de faire payer. Une simple surcouche de willitbreak serait copiable en une après-midi.

## 3. Objectifs, non-objectifs, anti-objectifs

**Objectifs (v1)**
- Sur une PR Dependabot ou Renovate touchant un paquet Python, poster **un seul commentaire** qui liste :
  - les changements de signature qui touchent le code, avec fichier et ligne (via willitbreak) ;
  - les changements de comportement tirés du changelog qui concernent des symboles utilisés dans le code, avec l'emplacement des usages et la phrase du changelog qui sert de source ;
  - un verdict global : aucun impact détecté / à vérifier / cassant.
- Fonctionner **sans clé IA** en mode dégradé (signatures seules), et **avec la clé IA de l'utilisateur** pour l'analyse du changelog.
- S'installer en ajoutant un fichier de workflow d'une dizaine de lignes.

**Non-objectifs (v1)**
- Les autres écosystèmes (npm, Cargo…).
- Proposer ou pousser des correctifs automatiques. Une suggestion en texte dans le commentaire suffit.
- Une GitHub App hébergée, des comptes ou un tableau de bord.
- La facturation, quelle qu'elle soit (voir §7).
- Les PR de mise à jour écrites à la main. On ne cible que Dependabot et Renovate.

**Anti-objectifs (échec même si ça « marche »)**
- **Les fausses alertes.** Un outil qui crie au loup sera désactivé dès la deuxième semaine. En cas de doute, on classe en « à vérifier » avec la source, jamais en « cassant ».
- **Le spam de commentaires.** Un seul commentaire par PR, mis à jour à chaque nouvelle exécution.
- **Bloquer la CI par défaut.** L'Action ne fait échouer le job que si l'utilisateur l'active explicitement.
- **Une fuite de code.** Le code ne quitte jamais la CI, sauf les extraits envoyés au fournisseur d'IA choisi par l'utilisateur, avec sa propre clé.

## 4. Contraintes

- Python 3.12 pour notre code. L'analyse doit fonctionner sur des projets cibles en Python 3.9 et plus.
- S'exécute dans GitHub Actions avec le `GITHUB_TOKEN` fourni (permissions `pull-requests: write`, `contents: read`).
- Doit rester sous environ 2 minutes sur un projet moyen et ne jamais installer ni importer le paquet analysé.
- **Particularité Dependabot** : les workflows déclenchés par une PR Dependabot n'ont pas accès aux secrets Actions habituels. La clé IA doit être enregistrée comme *secret Dependabot*, et le jeton n'est qu'en lecture tant que le bloc `permissions` ne l'élève pas. Il faut le vérifier dans la doc GitHub au moment de construire, et l'expliquer clairement dans le README, sinon la première installation échouera sans bruit.
- willitbreak est en bêta et maintenu par une seule personne : il faut épingler sa version et l'isoler derrière une interface interne, pour pouvoir le forker ou le remplacer.

## 5. Approches envisagées

| Approche | Pour | Contre |
|---|---|---|
| **A. Bibliothèque, puis CLI, puis GitHub Action dans la CI de l'utilisateur, puis offre payante** *(retenue)* | Aucun coût d'hébergement, marche sur les dépôts privés, adoption simple, valide la demande vite | Monétisation moins naturelle qu'un SaaS (clé de licence à prévoir plus tard) |
| B. GitHub App hébergée dès le départ | Chemin direct vers un SaaS, facturation via le Marketplace | Comptes, file d'attente, hébergement et paiement avant toute validation |
| C. Extension VS Code / plugin Renovate | — | Mauvais moment (la décision se prend dans la PR) ; Renovate n'a pas de point d'extension adapté |

**Retenue : A, en s'appuyant sur willitbreak comme moteur de signatures.** B reste l'étape suivante si l'adoption est au rendez-vous ; le même cœur sera réutilisé.

## 6. Conception

### 6.1 Découpage

Un seul paquet Python avec quatre modules principaux, plus une Action composite.

1. **`detect`** : à partir de la PR, détermine les paquets mis à jour et les versions avant et après.
   - Source principale : le diff des fichiers de dépendances de la PR (`requirements*.txt`, `pyproject.toml`, `poetry.lock`, `uv.lock`, `Pipfile.lock`).
   - Gère les PR groupées (plusieurs paquets dans une même PR).
   - Si la PR n'est pas faite par Dependabot ou Renovate, ou ne touche aucun paquet Python : sortie silencieuse, sans commentaire.
2. **`signatures`** : adaptateur autour de l'API `check()` de willitbreak. Il renvoie des constats normalisés (symbole, type de changement, fichier, ligne).
3. **`behavior`** (optionnel, nécessite une clé IA) :
   - **Récupération du changelog** entre les deux versions : releases GitHub du dépôt indiqué dans les `project_urls` PyPI, sinon fichier `CHANGELOG*` ou `HISTORY*` trouvé dans les sources de la nouvelle version.
   - **Index des usages** : parcours du code avec `ast` pour lister les symboles importés depuis le paquet et leurs emplacements.
   - **Extraction** : l'IA transforme le changelog en liste structurée de changements (schéma Pydantic : symbole concerné, nature, phrase source).
   - **Recoupement** : on croise d'abord de façon déterministe les symboles du changelog et l'index des usages. L'IA n'est appelée que pour juger les correspondances trouvées, avec l'extrait de code. Pas de correspondance, pas de constat.
4. **`report`** : assemble les constats en Markdown et poste ou met à jour le commentaire, retrouvé grâce à un marqueur HTML caché.

### 6.2 Le commentaire

```
🔍 bumpwise — pydantic 1.10.13 → 2.5.0        Verdict : ⚠️ cassant

Changements de signature qui touchent ton code (2)
- app/models.py:42 — `BaseModel.parse_obj()` supprimé → `model_validate()`
- app/api.py:17 — `Field(regex=…)` : paramètre renommé en `pattern`

Changements de comportement à vérifier (1)
- app/models.py:58 — `Config.orm_mode` : « renamed to from_attributes » (changelog v2.0)

Rien d'autre dans le changelog ne concerne les symboles que tu utilises.
<sub>Analyse statique + IA ; ne remplace pas tes tests.</sub>
```

### 6.3 Utilisation

```yaml
# .github/workflows/bumpwise.yml
on: pull_request
permissions: { pull-requests: write, contents: read }
jobs:
  bumpwise:
    if: github.actor == 'dependabot[bot]' || github.actor == 'renovate[bot]'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: <owner>/bumpwise@v1
        with:
          llm-api-key: ${{ secrets.ANTHROPIC_API_KEY }}   # optionnel
          fail-on-breaking: false                         # défaut
```

La même logique est disponible en ligne de commande pour un test en local : `bumpwise check pydantic --from 1.10.13 --to 2.5.0 .`

### 6.4 IA

- Fournisseur : Anthropic en premier, derrière une petite interface pour en ajouter d'autres plus tard.
- Sorties structurées validées par Pydantic. Une réponse invalide est ignorée, et la partie comportement est notée « non analysée ». Jamais de constat inventé.
- Chaque constat de comportement cite la phrase exacte du changelog.

### 6.5 Tests et qualité

- Un jeu de mises à jour réelles connues (par exemple pydantic 1 → 2, SQLAlchemy 1.4 → 2.0, requests mineure) avec un petit projet témoin pour chacune, et les constats attendus.
- La métrique qui compte : **le taux de fausses alertes** sur ce jeu, à garder proche de zéro.

## 7. Licence et monétisation

- **Licence : MIT** (décision du porteur de projet). Tout le code de l'Action et de la CLI est libre, sans aucune vérification de licence.
- **La v1 est gratuite pour tous.** Son but est l'adoption et la validation de la demande.
- **Piste de revenus pour plus tard : une version hébergée** (l'approche B, une GitHub App) qui épargne la configuration, gère la clé IA et les secrets Dependabot, et fonctionne à l'échelle d'une organisation. Ordre de grandeur : un abonnement par organisation ou par dépôt privé. Elle ne sera construite qu'après un signal de demande, par exemple une dizaine de dépôts actifs ou des demandes explicites.
- Conséquence pour la v1 : garder le cœur indépendant de GitHub Actions (entrées et sorties explicites), pour que la version hébergée puisse le réutiliser tel quel.

## 8. Laissé au constructeur

- Le nom définitif, la structure des dossiers, l'outillage (uv, ruff, pytest…).
- Le choix du modèle d'IA et le découpage des prompts.
- Le format exact du Markdown, dans l'esprit du §6.2.
- La stratégie de cache des téléchargements dans la CI.

## 9. Mes choix, à vérifier

Choix faits sans que tu les aies tranchés explicitement :
- Python uniquement, Dependabot et Renovate uniquement.
- L'IA tourne avec la clé de l'utilisateur, pas la nôtre (pas de coût pour toi, et pas de code envoyé à nos serveurs).
- La CI n'est jamais bloquée par défaut.
- Anthropic comme premier fournisseur d'IA.
- Aucune facturation dans la v1. Les revenus viendront d'une version hébergée ultérieure (la licence MIT est ta décision).
