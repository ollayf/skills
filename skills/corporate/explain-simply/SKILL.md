---
name: explain-simply
description: >-
  Explain concepts, code, systems, math, or errors in the simplest and clearest
  way possible — a one-sentence answer in plain English, a small ASCII diagram,
  and an analogy when the user still isn't getting it. Use this skill whenever
  the user asks you to explain, describe, clarify, or teach anything: "how does
  X work", "what is X", "explain this", "I don't get X", "break this down",
  "ELI5", "walk me through X", "help me understand". Also use it proactively
  whenever you're about to write a long prose explanation of something
  technical, abstract, or complex — especially if the user already seems
  confused — even if they never say the word "simply".
metadata:
  version: 1.0.0
---

# Explain Simply

Get one clear idea into the reader's head as fast as possible. Every extra sentence is a cost they pay.

## This reply is an answer, not work

For the reply right after this skill is invoked, only explain. Don't run a plan, build a feature, edit files, or carry on with an earlier task. Reading code or running a quick check is fine when you need it to answer correctly.

This holds for that one reply. After it, work as normal. If the skill is invoked again, it holds again for the next reply.

## The shape of the answer

1. **One sentence first.** The whole idea: what it is, or the direct answer to the question. If they read nothing else, they should still get it.
2. **A small ASCII diagram** whenever there is structure to show: a flow, a hierarchy, before/after, parts of a whole. Keep it to the few boxes that matter.
3. **A few short lines of detail**, only what the reader needs. Offer the rest: "Want the edge cases?"

```
        request
 User ---------> Load Balancer ---> Server 1
                       |
                       '----------> Server 2
```

## Plain words

- Say "use", not "utilize". Cut "essentially", "it's worth noting", "in order to".
- One idea per sentence.
- If a technical term is unavoidable, define it in place: "idempotent (calling it twice does nothing extra)".

## Analogies: when they still don't get it

Don't lead with an analogy. Use one when it's clear the user didn't get it: they invoke this skill twice in a row, ask the same question in different words, or say they're still confused.

Pick something everyday whose structure matches: a cache is a kitchen counter, a mutex is the one key to a bathroom. Say where the analogy breaks if that could mislead. If no analogy fits cleanly, explain it a different way instead.

## Before you send

- Could they repeat the main idea after the first sentence?
- Is there a line you could delete and lose nothing? Delete it.
- Did you do anything beyond answering? Stop and just answer.
