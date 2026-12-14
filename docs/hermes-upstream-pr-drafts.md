# Upstream PR Drafts — nousresearch/hermes-agent

> **Draft — nicht eingereicht.** Noch nicht an Upstream übermittelt, nichts gepusht,
> kein GitHub-Token verwendet. Texte sind bewusst auf Englisch (Upstream-Repo-Sprache).
>
> Stand: 2026-12-14. Unsere Builds basieren auf **v1.0.3**; beide Patches laufen als
> Build-Zeit-Patches (`hermes/scripts/patch_stall_guard_*.py`) gegen das Image
> unter `/opt/hermes/`.
>
> **Aktualität (via GitHub-API, öffentlich, 2026-12-14):** Upstream hat am
> 2026-12-14 **v1.0.4** released (`api.github.com/repos/NousResearch/hermes-agent/releases/latest`).
> Beide Anker wurden gegen die Raw-Dateien von Tag `v1.0.4` geprüft und **existieren
> unverändert**:
> - `agent/agent_runtime_helpers.py`: `_TRAILING_CONTINUE_INTENT_RE` endet weiterhin
>   auf `r"|\bnow i(?:['\u2019]ll| will)\b|\bnext[,:] i\b)"` (Zeile ~2830).
> - `agent/turn_final_response.py`: `import logging` (Z. 11), `def finish_text_response(`
>   (Z. 179), der komplette Stall-Block mit `codex_ack_continuations < 2` (Z. 267–276)
>   sowie beide `(%d/2)`-Logstrings (Z. 313/315) sind vorhanden.
> Die Patches greifen also auch in v1.0.4 unverändert.

---

## PR 1 — Stall guard: recognize German action announcements

**Files touched:** `agent/agent_runtime_helpers.py` (`_TRAILING_CONTINUE_INTENT_RE`, `trailing_continue_intent`)

### Title

```
agent: recognize German action announcements in the stall guard's trailing continue-intent detector
```

### Problem

The stall guard (`agent.stall_guards`) catches turns that end **without a tool
call** on a trailing "next action" announcement and re-prompts the agent to
actually act. The detector regex `_TRAILING_CONTINUE_INTENT_RE` currently only
knows English announcement forms:

```python
_TRAILING_CONTINUE_INTENT_RE = re.compile(
    r"(?:\blet me now\b|\bi(?:['\u2019])?ll now\b|\bi will now\b"
    r"|\bnow i(?:['\u2019]ll| will)\b|\bnext[,:] i\b)"
    r"[^.!?\n]{0,100}[.:\u2026]?\s*$", re.IGNORECASE,
)
```

German announcements slip through. German word order commonly **inverts** the
pronoun (`"<verb> ich …"`), and the plain first-person form (`"ich <verb> …"`)
is not covered either — the English patterns require `i'll` / `i will` /
`now i` / `next, i`. A turn that ends on a German announcement is therefore
returned to the user as the "final" answer, with the promised action never
performed.

Observed in production (2026-12-12, YAZIO tool profile): the agent answered

> "Ich versuche es jetzt nochmal. Zuerst suche ich die Produkte in YAZIO, dann
> trage ich das Abendessen ein."

…made **zero tool calls**, and the turn ended. The guard did not fire because
neither `ich trage` nor `trage ich` matches any alternative in the regex.

### Reproduction

1. User asks (German): *"Trage das Abendessen in YAZIO ein."*
2. Model replies with a plan instead of acting:
   `"Ich versuche es jetzt nochmal. Zuerst suche ich die Produkte in YAZIO, dann trage ich das Abendessen ein."`
3. No tool call happens; `trailing_continue_intent()` returns `False` (no
   English/thai pattern matches the German tail), so the turn ends and the
   announcement is delivered as the final answer.
4. Expected: the stall guard re-prompts ("do it now") instead of ending the turn.

### Fix

Extend the same regex with German first-person announcement forms — both word
orders (`ich <verb>` and the inverted `<verb> ich`), the usual filler words
(*Moment / Sekunde / Augenblick*), and ASCII-fallback spellings (`ue`/`oe`/`ae`)
so the pattern survives encoding normalisation:

```diff
 _TRAILING_CONTINUE_INTENT_RE = re.compile(
     r"(?:\blet me now\b|\bi(?:['\u2019])?ll now\b|\bi will now\b"
-    r"|\bnow i(?:['\u2019]ll| will)\b|\bnext[,:] i\b)"
+    r"|\bnow i(?:['\u2019]ll| will)\b|\bnext[,:] i\b"
+    # German: announced next action at end of text ("Ich trage das jetzt ein.",
+    # "Zuerst suche ich die Produkte ...", "Moment.")
+    r"|\bich (?:werde|versuche|korrigiere|wiederhole|trage|logge|suche|mache"
+    r"|pr(?:ü|ue)fe|schaue|starte|lege|f(?:ü|ue)ge|erg(?:ä|ae)nze|aktualisiere"
+    r"|erfasse|notiere|buche|hole|speichere|lade|setze|öffne|oeffne)\b"
+    r"|\b(?:versuche|korrigiere|wiederhole|trage|logge|suche|mache|pr(?:ü|ue)fe"
+    r"|schaue|starte|lege|f(?:ü|ue)ge|erg(?:ä|ae)nze|aktualisiere|erfasse|notiere"
+    r"|buche|hole|speichere|lade|setze|öffne|oeffne)\s+(?:es\s+)?(?:jetzt\s+"
+    r"|gleich\s+|zuerst\s+|nochmal\s+)?ich\b"
+    r"|\b(?:einen )?moment\b|\bsekunde\b|\baugenblick\b)"
     r"[^.!?\n]{0,100}[.:\u2026]?\s*$", re.IGNORECASE,
 )
```

Nothing else changes: the detector still only inspects the message **tail**
(last 160 chars, ≤400-char replies) and still shares the bounded continuation
counter (max 2 nudges per turn), so the blast radius of a false positive stays
one extra model round.

### Tests / evidence

- Production incident 2026-12-12 (YAZIO profile): quote above, zero tool calls,
  turn ended with the promise. With the extended regex,
  `trailing_continue_intent("… dann trage ich das Abendessen ein.")` matches.
- Unit-test suggestions:
  - `trailing_continue_intent("Ich trage das jetzt in YAZIO ein.")` → `True`
  - `trailing_continue_intent("Zuerst suche ich die Produkte, dann trage ich es ein.")` → `True`
  - `trailing_continue_intent("Moment.")` → `True`
  - `trailing_continue_intent("Das Abendessen wurde eingetragen.")` → `False`
    (past tense / report, no announcement)
  - English behaviour unchanged: all existing test cases must keep passing.

### Risks / side effects (honest assessment)

- **Language-specific regex in upstream:** the maintainer team may prefer a
  language-agnostic approach (e.g. hook or per-locale pattern table) over
  inline German alternatives. The diff is deliberately additive — easy to
  reject, easy to restructure.
- **False positives are cheap but not free:** a German sentence that *ends* on
  one of the filler words or verbs without announcing anything (rare given the
  tail-only window) costs at most 2 extra model rounds per turn — bounded by
  the existing `codex_ack_continuations` cap.
- **Encoding robustness:** patterns are written with both native umlauts and
  ASCII fallbacks (`pr(?:ü|ue)fe`), so byte-level normalisation does not
  silently disable them.
- The patch script we use aborts the image build if upstream reformulates the
  anchor line, so a silent no-op drift is unlikely on our side.

---

## PR 2 — Stall guard: second condition based on the user's requested action

**Files touched:** `agent/turn_final_response.py` (`finish_text_response`, plus module-level helper and import additions)

### Title

```
agent: add user-requested-action fallback to the stall guard
```

### Problem

The stall guard's first condition (`trailing_continue_intent`) matches **fixed
formulations** of an announced next action. Any wording not in the regex list
("Lass mich das kurz machen.", "Das erledige ich gleich.", non-English phrasings)
rides through, and the user's task is lost: the turn ends without a single tool
call while the user explicitly asked for an action.

The structural fix is not another pattern list but a **second, intent-based
condition**: if the *user's message* requested an action and the turn ended
with **zero tool results**, the answer is almost always a bare announcement —
regardless of how the model phrased it.

### Reproduction

1. User: *"Trage das Abendessen in YAZIO ein."* (contains an action verb).
2. Model replies with any phrasing the trailing-regex does not know, e.g.
   `"Lass mich das kurz machen."` — no tool call, turn ends.
3. `trailing_continue_intent()` → `False`; guard silent; task lost.
4. Expected: guard re-prompts because the user asked for an action and nothing
   was executed.

### Fix

In `turn_final_response.py`:

1. Add `import os`, `import re`.
2. Module-level helper + config:

```python
_USER_ACTION_RE = re.compile(
    r"\b(?:"
    r"trag|eintrag|logg|speicher|erfass|notier|buch|hol|such"
    r"|erg(?:ä|ae)nz|aktualisier|leg|f(?:ü|ue)g|mach|starte|setz|schalt"
    r"|(?:ö|oe)ffne|pr(?:ü|ue)f|schau|versuch|korrigier|l(?:ö|oe)sch"
    r"|schick|send|zeig|nenn|berechn|erstell|anleg|wiederhol|nochmal|erneut"
    r"|erledig|k(?:ü|ue)mmer|bearbeit|eingeb|einpfleg|hinterleg|vorbereit"
    r")\w*\b",
    re.IGNORECASE,
)

# How often a turn may be re-prompted at most. 2 was not enough: each nudge
# often moves the agent only one step forward (tool_search -> tool_describe ->
# actual call), then the turn again ends on an announcement. Env-tunable.
_STALL_NUDGE_CAP = max(1, int(os.getenv("HERMES_STALL_NUDGE_CAP", "4")))


def user_requested_action(user_message: Any) -> bool:
    """True when the user's message demands an action.

    Internal tasks (follow-up proposals "### Task: …", summarisation prompts,
    "[System: …" lines) are NOT user intent — otherwise the agent would be
    pushed into executing somebody else's task.

    Accepts OpenAI multimodal messages (list of text/image parts); only text
    parts count. Everything else falls back to ``str(...)``.
    """
    if user_message is None:
        text = ""
    elif isinstance(user_message, list):
        text = " ".join(
            part.get("text", "")
            for part in user_message
            if isinstance(part, dict) and part.get("type") in (None, "text")
        )
    else:
        text = str(user_message)
    text = text.strip()
    if not text or text.startswith("[System:"):
        return False
    if len(text) > 800 or text.startswith("#") or "### Task:" in text:
        return False
    return bool(_USER_ACTION_RE.search(text))
```

3. Extend the stall condition — intent only fires when the turn did **no tool
   work at all**, so a finished answer after real work is never re-prompted:

```diff
     _stall_text = agent._strip_think_blocks(final_response or "")
+    # Only for the intent guard: did this turn execute any tools at all?
+    _stall_tool_rows = tool_results_this_turn(messages)
     _stall_continue_intent = (
         bool(getattr(agent, "_stall_guards", True))
         and agent.valid_tool_names
         and codex_ack_continuations < 2
         and (
             trailing_continue_intent(_stall_text)
             or (bool(_promoted) and promoted_reasoning_announces_action(_stall_text))
+            # User intent: only when the turn has NOT done anything yet,
+            # otherwise a finished answer after completed work would be
+            # re-prompted and the user would get "already reported above".
+            or (user_requested_action(user_message) and _stall_tool_rows == 0)
         )
     )
```

4. Make the nudge cap configurable (default 4 instead of 2):

```diff
-        and codex_ack_continuations < 2
+        and codex_ack_continuations < _STALL_NUDGE_CAP
```
plus the two log-message format strings `(%d/2)` → dynamic cap.

Note: `tool_results_this_turn(messages)` is already imported and used a few
lines below in `finish_text_response` (verified in v1.0.4), and `user_message`
is already in scope there — the helper needs no new plumbing.

### Tests / evidence

- Production usage in our image since 2026-12: turns ending on unrecognised
  announcement wordings after a German action request are now caught; limit
  4 nudges needed because each nudge typically advances one step
  (tool_search → tool_describe → call).
- Unit-test suggestions:
  - `user_requested_action("Trage das Abendessen ein.")` → `True`
  - `user_requested_action("Was ist YAZIO?")` → `False`
  - `user_requested_action("### Task: Predict tomorrow's calories")` → `False`
    (internal follow-up task must not trigger)
  - `user_requested_action(None)` / `user_requested_action([{"type": "image_url", …}])` → `False`
  - Multimodal: `[{"type": "text", "text": "Logge das ein."}, {"type": "image_url", …}]` → `True`
  - Guard integration: turn with 2 tool results + action-requesting user message →
    **no** nudge (`_stall_tool_rows == 0` is required).

### Risks / side effects (honest assessment)

- **False positives cost model rounds:** broad verb stems (`mach|zeig|hol|such…`)
  can match a user question that only *looks* like an action request
  ("Zeig mir die Übersicht"). If the model then answers from context without
  tools, the guard re-prompts unnecessarily. Bounded: only when zero tools ran
  this turn, and at most `_STALL_NUDGE_CAP` times. A missed real hit costs the
  entire task, which is why we chose "deliberately coarse".
- **Cap change affects sibling guards:** the cap replacement
  (`codex_ack_continuations < 2` → `< _STALL_NUDGE_CAP`) is a plain
  string-replace in our build script and therefore hits **all three** guards
  sharing the counter in `finish_text_response` — stall, degenerate-final
  (#103483) and codex-ack. For an upstream PR this should be split: only the
  stall guard's cap goes to 4 (or all three, as an explicit, discussed change —
  not silently). This is the one point where our image patch and a clean
  upstream patch would differ.
- **Env read at import time:** `_STALL_NUDGE_CAP` is read once at module import;
  runtime ENV changes are not picked up. Acceptable for an image build, worth a
  comment upstream.
- **Language dependence:** `_USER_ACTION_RE` stems are German. The *mechanism*
  (user intent + zero tool rows) is language-agnostic; the pattern list is a
  configuration detail a maintainer may want to generalise or move.
- **One-shot / non-interactive mode:** the guard requires
  `agent.valid_tool_names` to be non-empty; tool-less one-shot runs are
  unaffected. Whether any upstream batch mode pipes interactive-style turns
  through `finish_text_response` we could not verify from the patch context —
  if so, batch users would see up to `cap − 1` extra rounds.
- **"Already reported above" loop:** without the `_stall_tool_rows == 0`
  requirement, completed work would be re-prompted and the model would answer
  with a summary-of-summary. The zero-tool condition is load-bearing; keep it.

---

## One PR or two?

**Decision: two PRs.**

1. **Independently revertable:** PR 1 is a pure regex extension (i18n
   completeness of an existing detector); PR 2 adds a new guard condition, a
   helper, an ENV knob and a cap change. Neither depends on the other — PR 1
   works without PR 2 and vice versa.
2. **Different review scope:** PR 1 is a ~10-line, low-risk pattern addition.
   PR 2 changes control flow in `finish_text_response` and touches the shared
   continuation counter — that discussion (esp. the cap question above) should
   not block the uncontroversial regex fix.
3. **Different rejection surfaces:** if maintainers prefer a locale table or a
   generic mechanism over inline German (plausible for both), each patch can be
   reworked independently.

Both live in the same subsystem and share the production evidence, so each PR
should reference the other as related context. If the maintainers signal a
preference for a single "German language support for the stall guard" PR, the
two sections above can be merged 1:1.
