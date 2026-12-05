"""Texts of the pull request comment, per language (English by default)."""

from __future__ import annotations

DEFAULT_LANGUAGE = "en"

_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "verdict": "Verdict:",
        "verdict.NO_IMPACT": "no impact detected",
        "verdict.CHECK": "to check",
        "verdict.BREAKING": "breaking",
        "title_many": "{n} packages updated",
        "sig_heading": "Signature changes that affect your code ({n})",
        "sig_not_analyzed": "Signature changes: not analyzed ({reason}).",
        "sig_skipped": "Signature changes: these files could not be analyzed: {files}.",
        "beh_heading": "Behavior changes to check ({n})",
        "beh_quote": "“{sentence}”",
        "beh_source": "changelog v{version}",
        "beh_source_guide": "migration guide",
        "beh_nothing_else": "Nothing else in the changelog or migration guide concerns the symbols you use.",
        "beh_no_key": "Behavior changes: not analyzed (no AI key configured).",
        "beh_not_analyzed": "Behavior changes: not analyzed ({reason}).",
        "unused": "Not imported directly by your code: {names}",
        "truncated": "… and {n} more locations not shown",
        "clamped": "… (comment shortened to fit GitHub's size limit)",
        "footer": "<sub>Static analysis + AI; does not replace your tests.</sub>",
        "reason.unknown": "unknown reason",
        "reason.unparsable_files": "files that could not be parsed: {detail}",
        "reason.internal_error": "internal error: {detail}",
        "reason.invalid_ai_response": "invalid AI response",
        "reason.signature_tool_error": "{detail}",
        "reason.changelog_not_found": "no changelog found ({detail})",
        "reason.changelog_too_long": "changelog too long ({detail} characters)",
        "reason.changelog_fetch_failed": "could not fetch the changelog: {detail}",
    },
    "fr": {
        "verdict": "Verdict :",
        "verdict.NO_IMPACT": "aucun impact détecté",
        "verdict.CHECK": "à vérifier",
        "verdict.BREAKING": "cassant",
        "title_many": "{n} paquets mis à jour",
        "sig_heading": "Changements de signature qui touchent ton code ({n})",
        "sig_not_analyzed": "Changements de signature : non analysés ({reason}).",
        "sig_skipped": "Changements de signature : ces fichiers n'ont pas pu être analysés : {files}.",
        "beh_heading": "Changements de comportement à vérifier ({n})",
        "beh_quote": "« {sentence} »",
        "beh_source": "changelog v{version}",
        "beh_source_guide": "guide de migration",
        "beh_nothing_else": "Rien d'autre dans le changelog ou le guide de migration ne concerne les symboles que tu utilises.",
        "beh_no_key": "Changements de comportement : non analysés (aucune clé IA configurée).",
        "beh_not_analyzed": "Changements de comportement : non analysés ({reason}).",
        "unused": "Non importés directement par ton code : {names}",
        "truncated": "… et {n} autres emplacements non affichés",
        "clamped": "… (commentaire raccourci pour respecter la limite de GitHub)",
        "footer": "<sub>Analyse statique + IA ; ne remplace pas tes tests.</sub>",
        "reason.unknown": "raison inconnue",
        "reason.unparsable_files": "fichiers non analysables : {detail}",
        "reason.internal_error": "erreur interne : {detail}",
        "reason.invalid_ai_response": "réponse IA invalide",
        "reason.signature_tool_error": "{detail}",
        "reason.changelog_not_found": "aucun changelog trouvé ({detail})",
        "reason.changelog_too_long": "changelog trop long ({detail} caractères)",
        "reason.changelog_fetch_failed": "impossible de récupérer le changelog : {detail}",
    },
}

LANGUAGES = tuple(_MESSAGES)


def normalize_language(value: str | None) -> str:
    """Return a supported language code; anything unknown or empty falls back to English."""
    code = (value or "").strip().lower()
    return code if code in _MESSAGES else DEFAULT_LANGUAGE


def t(language: str, key: str, **values: object) -> str:
    return _MESSAGES[normalize_language(language)][key].format(**values)
