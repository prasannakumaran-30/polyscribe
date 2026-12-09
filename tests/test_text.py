"""Tests for word counting and script detection."""

from app.core.text import count_words, detect_language, script_profile


class TestCountWords:
    def test_counts_english(self):
        assert count_words("book a meeting for tomorrow") == 5

    def test_counts_devanagari(self):
        assert count_words("मुझे एक बैठक चाहिए") == 4

    def test_counts_mixed(self):
        assert count_words("मुझे meeting schedule करनी है") == 5

    def test_collapses_extra_whitespace(self):
        assert count_words("  hello   world  \n there ") == 3

    def test_empty_is_zero(self):
        assert count_words("") == 0
        assert count_words("     ") == 0


class TestDetectLanguage:
    def test_pure_english_is_latin(self):
        assert detect_language("please book a cab for the airport") == "latin"

    def test_pure_hindi_is_devanagari(self):
        assert detect_language("कृपया हवाई अड्डे के लिए टैक्सी बुक करें") == "devanagari"

    def test_code_mixed_is_mixed(self, hinglish):
        assert detect_language(hinglish) == "mixed"

    def test_kannada_detected(self):
        assert detect_language("ನಮಸ್ಕಾರ ಹೇಗಿದ್ದೀರಿ") == "kannada"

    def test_one_stray_english_word_does_not_make_a_hindi_sentence_mixed(self):
        # A single short borrowed word is below the share floor, so a long Hindi
        # sentence stays labelled Hindi rather than mixed. This is the floor
        # doing its job; without it almost everything would read as code-mixed.
        text = "मैं कल सुबह दफ्तर जाऊंगा और वहाँ पर अपने सभी सहयोगियों से मिलूंगा ok"
        assert detect_language(text) == "devanagari"

    def test_digits_and_punctuation_only_falls_back(self):
        assert detect_language("123 456 ... !!!") == "und"
        assert detect_language("", fallback="none") == "none"

    def test_profile_shares_sum_to_one(self, hinglish):
        profile = script_profile(hinglish)
        assert set(profile) == {"latin", "devanagari"}
        assert abs(sum(profile.values()) - 1.0) < 1e-9
