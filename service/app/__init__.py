"""The Night Watch service.

The service decides whether a payment may go through, using a ruleset that
arrives in plain English and is compiled at runtime.

Layout:
  keywords.py  the keyword table - the single source of truth
  timeutil.py  timestamps, Dhaka hours, windows
  store.py     per-session state, isolated and lock-protected
  validator.py the envelope and the per-event field rules
  features.py  the fact and feature engine
  evaluator.py the rule engine
  compiler/    English -> compiled rules
  pipeline.py  the seven-step decision pipeline
  delivery.py  ordering, duplicates, gaps
  main.py      the HTTP surface
"""
