"""Language checks used by the LLM multilingual sweep (#27, #41). Offline: no model is called."""
import pytest

from gtt.eval.sweep import LANGUAGE_MARKERS, NATIVE_SCRIPT, script_of, stray_scripts


@pytest.mark.parametrize("text,script", [
    ("வணக்கம் Patel ji! Parachute 500 ml எத்தனை?", "TAMIL"),          # brand names in Latin don't flip it
    ("नमस्ते Friends Provisions ji, क्या दो मिनट हैं?", "DEVANAGARI"),
    ("నమస్కారం, ఆర్డర్ కన్ఫర్మ్ చేయనా?", "TELUGU"),
    ("ନମସ୍କାର, ଅର୍ଡର ନିଶ୍ଚିତ କରିବି?", "ORIYA"),
    ("নমস্কাৰ, মই মাৰিক'ৰ পৰা", "BENGALI"),
    ("Hello, shall I confirm the order?", "LATIN"),
    ("Vanakkam Patel ji, order confirm pannattuma?", "LATIN"),        # romanised Tamil is not Tamil script
])
def test_script_of(text, script):
    assert script_of(text) == script


def test_every_dataset_language_has_a_script():
    assert set(NATIVE_SCRIPT) >= {"Hindi", "Marathi", "Bengali", "Assamese", "Odia", "Tamil", "Telugu", "Kannada",
                                  "Malayalam", "Gujarati", "English"}


def test_stray_letters_from_another_script_are_caught():
    """Seen live: a Greek fragment inside Assamese ("আপোনাৰ δύই মিনিট")."""
    assert stray_scripts("আপোনাৰ δύই মিনিট সময় আছে নেকি?", "BENGALI") == {"GREEK"}
    assert stray_scripts("আপোনাৰ Parachute ৫০০ মিলি", "BENGALI") == set()      # Latin brand names are fine
    assert stray_scripts("মই মাৰিকʼৰ পৰা কৈছোঁ", "BENGALI") == set()             # the Assamese ʼ is not foreign


@pytest.mark.parametrize("lang,text,ok", [
    ("Assamese", "মই মাৰিক'ৰ পৰা ফ'ন কৰিছোঁ", True),
    ("Assamese", "আমি মারিকো থেকে ফোন করছি", False),          # Bengali spelling (র), not Assamese
    ("Bengali", "আমি মারিকো থেকে ফোন করছি", True),
    ("Marathi", "मी मारिकोकडून बोलत आहे", True),
    ("Marathi", "मैं मारिको से बोल रहा हूँ, क्या समय है", False),  # Hindi
    ("Hindi", "मैं मारिको से बोल रहा हूँ, क्या दो मिनट हैं?", True),
])
def test_sister_languages_are_told_apart(lang, text, ok):
    has, lacks = LANGUAGE_MARKERS[lang]
    assert (any(m in text for m in has) and not any(m in text for m in lacks)) == ok
