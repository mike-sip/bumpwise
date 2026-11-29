# bumpwise

Sais si une mise à jour de dépendance casse ton code avant de merger. Une GitHub Action qui commente les PR Dependabot et Renovate avec les changements d'API et les changements de comportement du changelog qui touchent vraiment ton code, avec fichier et ligne.

Un seul commentaire par PR, mis à jour à chaque exécution. En cas de doute, bumpwise écrit « à vérifier », jamais « cassant ».

## Exemple de commentaire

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

Seuls les changements de signature détectés par analyse statique (willitbreak) peuvent produire le verdict « cassant ». La partie IA ne fait que signaler des points « à vérifier », et chacun cite la phrase exacte du changelog.

## Installation

Ajoute `.github/workflows/bumpwise.yml` :

```yaml
on: pull_request
permissions: { pull-requests: write, contents: read }
concurrency: { group: "bumpwise-${{ github.event.pull_request.number }}", cancel-in-progress: true }
jobs:
  bumpwise:
    if: github.event.pull_request.user.login == 'dependabot[bot]' || github.event.pull_request.user.login == 'renovate[bot]'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: <owner>/bumpwise@v1
        with:
          llm-api-key: ${{ secrets.ANTHROPIC_API_KEY }}   # optionnel
          fail-on-breaking: false                         # défaut
```

Remplace `<owner>` par le propriétaire du dépôt de l'Action. Garde le `GITHUB_TOKEN` par défaut : le commentaire est retrouvé grâce à son auteur `github-actions[bot]`, et un jeton personnel créerait des commentaires en double.

Sans clé IA, bumpwise fonctionne en mode dégradé : signatures seulement.

### Pourquoi ma première exécution ne fait rien ?

Les workflows déclenchés par une PR Dependabot sont traités comme venant d'un fork (vérifié dans la doc GitHub, « Automating Dependabot with GitHub Actions » et « Troubleshooting Dependabot on GitHub Actions ») :

- Seuls les **secrets Dependabot** sont disponibles, pas les secrets Actions. Crée `ANTHROPIC_API_KEY` dans *Settings > Secrets and variables > Dependabot*, avec exactement le même nom. Sinon la clé est vide et l'analyse du changelog est silencieusement ignorée.
- Le `GITHUB_TOKEN` y est en **lecture seule** par défaut. Le bloc `permissions: { pull-requests: write, contents: read }` du workflow est obligatoire pour que le commentaire puisse être posté.
- L'acteur est `dependabot[bot]`, d'où la condition `if` du workflow. Elle porte sur l'auteur de la PR, pour rester valable quand un humain relance le job.

Les PR Renovate (GitHub App) sont des PR normales du dépôt : les secrets Actions y sont disponibles. Si tu utilises les deux, crée la clé dans les deux endroits.

## Inputs

| Input | Défaut | Description |
|---|---|---|
| `llm-api-key` | `""` | Clé API Anthropic pour l'analyse du changelog. Optionnelle. |
| `fail-on-breaking` | `"false"` | Fait échouer le job si le verdict est « cassant ». |
| `llm-model` | `"claude-opus-5-5"` | Modèle utilisé pour l'analyse du changelog. |
| `import-names` | `""` | Correspondances paquet=module quand les noms diffèrent. |
| `github-token` | `${{ github.token }}` | Jeton pour lire la PR et poster le commentaire. |

### `import-names`

Par défaut, le nom d'import est déduit du nom du paquet. Quand ils diffèrent, déclare-le, séparé par des virgules :

```yaml
with:
  import-names: "PyYAML=yaml, beautifulsoup4=bs4"
```

## Ligne de commande

Pour tester en local :

```
bumpwise check pydantic --from 1.10.13 --to 2.5.0 .
```

Options : `--import-name`, `--model`, `--fail-on-breaking`. La clé IA se lit dans `ANTHROPIC_API_KEY`, un jeton GitHub optionnel dans `GITHUB_TOKEN`.

## Ce qui est envoyé au fournisseur IA

Uniquement, et seulement si tu fournis une clé : des extraits de 7 lignes de ton code autour des usages des symboles concernés (avec les chemins de fichiers et les numéros de ligne), et le texte du changelog. Rien d'autre. Sans clé, rien ne quitte la CI.

## Limites

- Python seulement.
- PR Dependabot et Renovate seulement, pas les mises à jour écrites à la main.
- Les fichiers de dépendances de plus de 100 Mo (limite de l'API contents de GitHub) ne sont pas lus ; un avertissement est alors affiché dans les logs.
- L'analyse ne remplace pas tes tests. Elle ne propose pas de correctif automatique.
- Un paramètre nouvellement obligatoire n'est signalé que si l'appel l'omet clairement (appel sans argument positionnel) : certaines casses de ce type ne sont donc pas signalées.
- willitbreak est en bêta ; sa version est épinglée.

## Licence

MIT
