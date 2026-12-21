"""Optional LLM fallback. Deterministic parsers, rules and intents always run
first; this package is only reached when they fail, and everything works with
LLM_PROVIDER=none. See service.py for the cost controls."""
