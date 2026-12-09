"""Tests for detecting English that a recogniser wrote in Devanagari.

This is a heuristic, so the tests are about its behaviour at the edges rather
than a handful of happy cases: what it must catch, what it must never catch,
and the measured rates on a realistic vocabulary. The two numbers at the
bottom are the ones that matter — a change that improves recall by wrecking
precision should fail here.
"""

import pytest

from app.core.text import detect_language
from app.core.translit import (
    borrowing_share,
    classify_token,
    english_in_devanagari,
    phonetic_key,
    romanise,
    segment,
)

# Common Hindi, none of which may ever be reported as English.
HINDI_VOCABULARY = """
मैं तुम आप हम वह यह जो कौन क्या कैसे कब कहाँ क्यों है हैं था थी थे हूं
होगा रहा रही गया गई किया करना करता करती करते देना दिया लेना लिया जाना गए आना
आया कहना कहा सुनना देखना मिलना लगना रखना चलना उठना बैठना सोना खाना पीना पढ़ना
लिखना समझना सोचना बोलना पूछना बताना दिखाना भेजना लाना बनाना तोड़ना जोड़ना
अच्छा बुरा बड़ा छोटा नया पुराना लंबा मोटा पतला गरम ठंडा मीठा नमकीन
आदमी औरत बच्चा लड़का लड़की माता पिता भाई बहन दोस्त पड़ोसी शिक्षक छात्र
घर कमरा दरवाजा खिड़की छत दीवार बगीचा गाँव शहर देश दुनिया रास्ता गली
सुबह दोपहर शाम रात दिन हफ्ता महीना साल कल आज परसों अभी तब जब
एक दो तीन चार पांच छह सात आठ नौ दस बीस सौ हजार लाख
पानी दूध चाय रोटी चावल सब्जी फल मिठाई नमक चीनी तेल
हाथ पैर सिर आंख कान नाक मुंह दांत बाल दिल पेट पीठ
काम बात समय जगह तरह लोग नाम रंग खुशी गुस्सा डर
कृपया धन्यवाद नमस्ते शुभ सुंदर मुश्किल आसान जरूरी
सरकार अस्पताल मंदिर बाजार किताब कपड़ा जूता पैसा
""".split()

# English the recogniser transliterates, all of which should be caught.
BORROWINGS = {
    "मीटिंग": "meeting", "ऑफिस": "office", "अपडेट": "update", "टेस्ट": "test",
    "ट्रैफिक": "traffic", "टिकट": "ticket", "प्रोजेक्ट": "project",
    "मॉर्निंग": "morning", "वर्क": "work", "चेक": "check", "फाइल": "file",
    "थिस": "this", "वांट": "want", "जस्ट": "just", "लेटेस्ट": "latest",
    "एंड": "and", "कॉल": "call", "सिस्टम": "system", "सर्वर": "server",
    "नेटवर्क": "network", "पासवर्ड": "password", "कंप्यूटर": "computer",
    "लैपटॉप": "laptop", "मैनेजर": "manager", "क्लाइंट": "client",
    "शेड्यूल": "schedule", "डिलीवरी": "delivery", "कस्टमर": "customer",
    # Inflected forms, which a speaker uses as readily as the base word.
    "वांटेड": "wanted", "टेस्टेड": "tested", "वर्किंग": "working",
    "मीटिंग्स": "meetings", "अपडेटेड": "updated", "कॉलिंग": "calling",
    # /z/ written as ज, which the skeleton reads as j and never meets the s
    # of the English spelling.
    "रिजल्ट": "result", "यूजर": "user",
}


class TestRomanise:
    def test_simple_consonant_vowel(self):
        assert romanise("कल") == "kala"

    def test_matra_replaces_the_inherent_vowel(self):
        assert romanise("की") == "kee"

    def test_virama_suppresses_the_inherent_vowel(self):
        # Without this "जस्ट" romanises as jasata and never reaches "just".
        assert romanise("जस्ट") == "jasta"

    def test_independent_vowels(self):
        assert romanise("आज") == "aaja"

    def test_anusvara_before_a_labial_is_m(self):
        """कंप्यूटर is kam-pyootar, not kan-pyootar."""
        assert romanise("कंप्यूटर").startswith("kam")

    def test_anusvara_elsewhere_is_n(self):
        assert "n" in romanise("एंड")

    def test_nukta_letters_have_their_own_sound(self):
        assert "z" in romanise("ज़रूरत")

    def test_empty_input(self):
        assert romanise("") == ""

    def test_latin_passes_through_untouched(self):
        assert romanise("meeting") == ""


class TestPhoneticKey:
    def test_vowels_are_dropped(self):
        assert phonetic_key("test") == "tst"

    def test_doubled_letters_collapse(self):
        assert phonetic_key("office") == phonetic_key("ofice")

    def test_soft_c_is_an_s_sound(self):
        assert phonetic_key("office").endswith("s")

    def test_hard_c_is_a_k_sound(self):
        assert phonetic_key("call") == phonetic_key("kall")

    def test_ch_survives_as_its_own_sound(self):
        """Folding c to k before handling ch collapsed check to a bare k."""
        assert len(phonetic_key("check")) >= 2
        assert phonetic_key("check") == phonetic_key(romanise("चेक"))

    def test_y_counts_as_a_vowel(self):
        assert phonetic_key("system") == phonetic_key(romanise("सिस्टम"))

    def test_soft_g_is_a_j_sound(self):
        assert phonetic_key("manager") == phonetic_key(romanise("मैनेजर"))

    def test_w_and_v_are_the_same(self):
        assert phonetic_key("want") == phonetic_key("vant")

    def test_a_word_of_only_vowels_keeps_them(self):
        assert phonetic_key("aie") != ""

    def test_empty_input(self):
        assert phonetic_key("") == ""


class TestEnglishInDevanagari:
    @pytest.mark.parametrize("token,expected", sorted(BORROWINGS.items()))
    def test_borrowings_are_recognised(self, token, expected):
        assert english_in_devanagari(token) == expected

    @pytest.mark.parametrize("token", sorted(set(HINDI_VOCABULARY)))
    def test_hindi_is_never_called_english(self, token):
        assert english_in_devanagari(token) is None

    def test_punctuation_is_ignored(self):
        assert english_in_devanagari("मीटिंग।") == "meeting"
        assert english_in_devanagari("चेक,") == "check"

    def test_latin_input_returns_nothing(self):
        # Latin text is already visible as English; this only looks at
        # Devanagari.
        assert english_in_devanagari("meeting") is None

    def test_empty_input(self):
        assert english_in_devanagari("") is None
        assert english_in_devanagari("।") is None

    def test_the_direct_map_beats_the_heuristic(self):
        """पुलिस matched *please* phonetically; spelled out, it is police."""
        assert english_in_devanagari("पुलिस") == "police"


class TestMeasuredRates:
    """The two numbers that decide whether this feature is worth having."""

    def test_false_positive_rate_stays_under_two_percent(self):
        hits = [w for w in set(HINDI_VOCABULARY) if english_in_devanagari(w)]
        rate = len(hits) / len(set(HINDI_VOCABULARY))
        assert rate < 0.02, f"false positives: {hits}"

    def test_recall_stays_above_ninety_five_percent(self):
        missed = [t for t in BORROWINGS if not english_in_devanagari(t)]
        found = len(BORROWINGS) - len(missed)
        assert found / len(BORROWINGS) > 0.95, f"missed: {missed}"


class TestClassifyToken:
    def test_a_borrowing_is_tagged_with_its_english(self):
        assert classify_token("मीटिंग") == ("english-in-devanagari", "meeting")

    def test_plain_hindi_is_devanagari(self):
        assert classify_token("बैठक") == ("devanagari", None)

    def test_english_is_latin(self):
        assert classify_token("meeting") == ("latin", None)

    def test_a_token_without_letters(self):
        assert classify_token("123") == ("plain", None)

    def test_it_does_not_consult_the_mixed_label(self):
        """classify_token used detect_language, which now consults this
        heuristic, so a borrowed token classified itself as mixed and never
        reached the English branch."""
        kind, english = classify_token("वांट")
        assert kind == "english-in-devanagari"
        assert english == "want"


class TestSegment:
    def test_runs_rejoin_to_the_original(self):
        text = "मुझे कल morning एक meeting schedule करनी है"
        assert "".join(run["text"] for run in segment(text)) == text

    def test_adjacent_same_kind_tokens_merge(self):
        runs = segment("please send the invoice")
        assert len(runs) == 1
        assert runs[0]["kind"] == "latin"

    def test_borrowings_become_their_own_runs(self):
        runs = segment("मुझे मीटिंग चाहिए")
        kinds = [r["kind"] for r in runs]
        assert "english-in-devanagari" in kinds
        borrowed = next(r for r in runs if r["kind"] == "english-in-devanagari")
        assert borrowed["english"] == "meeting"

    def test_a_script_switch_starts_a_new_run(self):
        runs = segment("मुझे morning चाहिए")
        assert [r["kind"] for r in runs] == ["devanagari", "latin", "devanagari"]

    def test_empty_text(self):
        assert segment("") == [{"text": "", "kind": "plain", "english": None}]

    def test_runs_of_spaces_do_not_create_empty_runs(self):
        runs = segment("मुझे   morning")
        assert all(r["text"] for r in runs)


class TestBorrowingShare:
    def test_no_borrowings(self):
        assert borrowing_share("मैं कल आऊंगा") == 0.0

    def test_all_borrowings(self):
        assert borrowing_share("मीटिंग अपडेट") == 1.0

    def test_empty_text(self):
        assert borrowing_share("") == 0.0


class TestDetectLanguageWithBorrowings:
    def test_a_transliterated_sentence_is_called_mixed(self):
        """The case the whole module exists for: Chrome hands back a sentence
        that looks monolingual to a character count but is plainly a language
        switch."""
        text = "आई वांट जस्ट चेक थिस लेटेस्ट और मे देखना चाहता हूं"
        assert detect_language(text) == "mixed"

    def test_plain_hindi_stays_hindi(self):
        text = "मैं कल सुबह बाजार जाऊंगा और सब्जी खरीदूंगा"
        assert detect_language(text) == "devanagari"

    def test_one_borrowed_word_does_not_make_a_sentence_mixed(self):
        """A single loanword is ordinary Hindi, not a language switch."""
        text = "कृपया मुझे वह फाइल भेज दीजिए और बाकी काम कल देख लेंगे"
        assert detect_language(text) == "devanagari"

    def test_genuinely_two_script_text_is_still_mixed(self):
        assert detect_language("मुझे कल morning एक meeting चाहिए") == "mixed"

    def test_plain_english_stays_latin(self):
        assert detect_language("please send the invoice before Friday") == "latin"


class TestInflections:
    """Generated rather than enumerated, which is cheap but needs guarding."""

    def test_an_inflected_borrowing_is_found(self):
        assert english_in_devanagari("वांटेड") == "wanted"

    def test_a_plural_is_found(self):
        assert english_in_devanagari("मीटिंग्स") == "meetings"

    def test_a_participle_is_found(self):
        assert english_in_devanagari("वर्किंग") == "working"

    @pytest.mark.parametrize("hindi", ["रंग", "ठंडा"])
    def test_invented_forms_do_not_collide_with_hindi(self, hindi):
        """Inflecting function words produced *thened* and *oring*, and
        inflecting nouns produced *yearing* and *erroring*. Invented words are
        all cost and no recall, and each of these collided with real Hindi."""
        assert english_in_devanagari(hindi) is None


class TestCodeMixedThreshold:
    """A share alone is wrong in both directions, so the rule needs a count."""

    def test_one_borrowing_in_a_short_sentence_is_not_a_switch(self):
        assert detect_language("मुझे फाइल चाहिए") == "devanagari"

    def test_several_borrowings_in_a_long_sentence_is_a_switch(self):
        text = (
            "ही सो ई जस्ट वांटेड टू नो था मैं क्या कर रहा हूं मुझे देखना "
            "चाहता हूं कि वह मेरे से क्या हो सकता है और भी की रिजल्ट कैसे आएगा"
        )
        assert detect_language(text) == "mixed"

    def test_a_wall_of_hindi_stays_hindi(self):
        text = " ".join(["मैं कल सुबह बाजार जाऊंगा और सब्जी खरीदूंगा"] * 3)
        assert detect_language(text) == "devanagari"
