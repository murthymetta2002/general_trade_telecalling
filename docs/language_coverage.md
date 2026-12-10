# Speech coverage: the 10 dataset languages (#52, #33)

Spike run on 2026-12-10 with `python -m gtt.voice --spike`. Each language's test sentence ("Hello, I need ten packs of Parachute this time") is synthesised with Sarvam TTS (`bulbul:v3`), then transcribed with Sarvam STT (`saaras:v3`). The language code is always passed explicitly (NFR-11). Times are single requests from India over a home connection.

| Language | STT code | TTS code | TTS ms | Audio s | STT ms | Heard back | Script | 'ten' kept |
|---|---|---|---|---|---|---|---|---|
| Hindi | hi-IN | hi-IN | 1582 | 2.6 | 980 | नमस्ते, इस बार पैराशूट के 10 पैक चाहिए। | yes | yes |
| English | en-IN | en-IN | 2932 | 2.9 | 460 | Hello, I need ten packs of Parachute this time. | yes | yes |
| Tamil | ta-IN | ta-IN | 2641 | 2.8 | 452 | வணக்கம், இந்த முறை பாராசூட் 10 பேக் வேண்டும். | yes | yes |
| Gujarati | gu-IN | gu-IN | 2567 | 3.0 | 1223 | નમસ્તે, આ વખતે પેરાશૂટના દસ પેક જોઈએ. | yes | yes |
| Marathi | mr-IN | mr-IN | 2457 | 3.3 | 1022 | नमस्कार, यावेळी पॅराशूटचे दहा पॅक हवे आहेत. | yes | yes |
| Telugu | te-IN | te-IN | 2381 | 3.2 | 539 | నమస్కారం, ఈసారి పారాచూట్ పది ప్యాక్లు కావాలి. | yes | yes |
| Kannada | kn-IN | kn-IN | 2736 | 3.0 | 448 | ನಮಸ್ಕಾರ, ಈ ಬಾರಿ ಪ್ಯಾರಾಶೂಟ್ 10 ಪ್ಯಾಕ್ ಬೇಕು. | yes | yes |
| Malayalam | ml-IN | ml-IN | 1632 | 3.0 | 490 | നമസ്കാരം, ഇത്തവണ പാരാസ്യൂട്ട് 10 പാക്ക് വേണം. | yes | yes |
| Bengali | bn-IN | bn-IN | 1659 | 3.1 | 471 | নমস্কার, এবার প্যারাশুটের দশটা প্যাক লাগবে। | yes | yes |
| Odia | od-IN | od-IN | 1553 | 3.0 | 511 | ନମସ୍କାର, ଏଥର ପାରାସୁଟ ଦଶଟି ପ୍ୟାକ ଦରକାର। | yes | yes |
| Assamese | as-IN | **bn-IN** (fallback) | 2439 | 3.3 | 567 | নমস্কাৰ, এইবাৰ পেৰাছোটৰ 10-টা পেক লাগে। | yes | yes |

## Voice orders, end to end (#33)
On 2026-12-10, real Sarvam audio in both directions with the rule-based agent: each retailer line was synthesised, transcribed, answered and spoken back.
| Retailer | Language | Result |
|---|---|---|
| R003 Friends Provisions | Hindi, then "Can we talk in English please?" | The switch was confirmed, and every later reply was spoken with the English voice. 10 × Parachute 500 ml, read-back, "Yes, confirm it" → **ORD-20261120-0001** |
| R010 Patel Provisions | Tamil | "பாராசூட் ஐநூறு எம்எல் பத்து பேக் அனுப்புங்க" → 10 × Parachute 500 ml; the cross-sell was declined; read-back, then "ஆம், உறுதி செய்யுங்க" → **ORD-20261120-0002** |
| R017 Ganesh Mart | Bengali | "প্যারাশুট পাঁচশো এমএল দশটা প্যাক পাঠান" → 10 × Parachute 500 ml; read-back, then confirmed → **ORD-20261120-0003** |

The first attempt failed in Tamil and Bengali: STT returned native script, which the rule engine doesn't read. Fixed by D-50 (translit STT for rule mode, spoken pack sizes).

## Gaps and fallbacks
- **Assamese TTS:** `as-IN` is behind a beta-access gate on both `bulbul:v3` and `bulbul:v4-flash` ("Please request beta access to as-IN"). **Fallback (tested above):** Bengali TTS reads the Assamese text. Both use the Eastern Nagari script, and the round trip came back as Assamese (ৰ kept) with the number intact. Assamese STT works natively with `as-IN` (D-46).
- **Next step if the fallback isn't good enough for a real Assamese retailer:** request Sarvam beta access for `as-IN`, then remove the one-line `TTS_FALLBACK` entry in `gtt/voice.py`. The policy in #52, offering Hindi and logging the preference for a human follow-up, isn't needed while the fallback works.
- **No Sarvam key (rule mode, hosted demo):** the console uses the browser's own speech recognition and synthesis with the same language codes (Odia is `or-IN` in browsers). Coverage then depends on the browser. Chrome recognises all 10 languages, while the voices installed on the machine decide which languages it can speak. The transcript is always on screen, so a missing voice never blocks the call.

## Per-language configuration (#33)
`gtt/voice.py`: `LANG_CODES` (STT and TTS), `TTS_FALLBACK` (Assamese → bn-IN), and `BROWSER_CODES` (no-key mode). The language comes from the retailer's `Preferred_Language`, or from a mid-call switch (S4.4): every TTS request uses `session.language` at that moment, so a Hindi → English switch takes effect on the very next reply.
