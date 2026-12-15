"""Synthetic final transcripts through the same interview API used by /live."""

import unittest

from lingala.dialogue import Interview, OPENING
from lingala.live_dialogue import make_interview
from lingala.web import WEB_OPENING


SCRIPTS = {
    "pt": ("Sim, eu aceito participar.", "Eu tenho vinte e cinco anos.", "Eu penso na dor no braço.",
           "A agulha me dá medo.", "Eu confio na minha médica.", "Não tenho mais nada a dizer."),
    "en": ("Yes, I agree to participate.", "I am twenty five years old.", "I think about the pain in my arm.",
           "Needles scare me.", "I trust my doctor.", "Nothing else, thank you."),
}
STAGES = ("consent", "age", "perception", "probe", "information", "closing")


def interview(lang, *texts):
    call = make_interview(lang)
    call.start()
    for text in texts:
        call.respond(text)
    return call


class LiveDialogueTests(unittest.TestCase):
    def assertStopped(self, call, status):
        self.assertTrue(call.done)
        self.assertEqual(call.stage, "done")
        result = call.result()
        self.assertEqual(result["status"], status)
        self.assertEqual(result["answers"], {})
        self.assertEqual(result["themes"], [])
        self.assertEqual(call.start(), "")
        self.assertEqual(call.respond("Yes, sim!"), "")
        self.assertEqual(call.result(), result)

    def test_unknown_languages_never_fall_back(self):
        for lang in ("", "fr", "PT", "pt-BR", None):
            with self.subTest(lang=lang), self.assertRaises(ValueError):
                make_interview(lang)

    def test_lingala_uses_web_disclosure_including_on_retry(self):
        for text in ("zongela", "peut-être", ""):
            call = make_interview("ln")
            self.assertIsInstance(call, Interview)
            self.assertEqual(call.start(), WEB_OPENING)
            self.assertTrue(call.respond(text).endswith(WEB_OPENING))
            self.assertEqual(call.start(), WEB_OPENING)
            self.assertEqual(Interview().start(), OPENING)
            self.assertNotIn("ordinatere", WEB_OPENING)
            self.assertStopped(interview("ln", text, text), "unconfirmed")

    def test_lingala_preserves_original_rules_and_outcomes(self):
        turns = ("Nandimi kosangana", "Nasili kokokisa", "Nabangaka pasi", "Maman", "Monganga", "Matondi")
        for last, status in ((turns[-1], "completed"), ("Naboyi", "withdrawn"), ("J'ai 17 ans", "ineligible")):
            call, original = interview("ln"), Interview()
            original.start()
            for text in (*turns[:-1], last):
                self.assertEqual(call.respond(text), original.respond(text))
                self.assertEqual(call.stage, original.stage)
                self.assertEqual(call.result(), original.result())
            self.assertEqual(call.result()["status"], status)

    def test_disclosure_before_two_separate_gates(self):
        for lang, yes, cues, age, vaccine in (
            ("pt", "sim", ("vacinas", "fictícias", "opcional", "pular", "parar", "aceita"), "dezoito", "vacina"),
            ("en", "yes", ("vaccines", "made-up", "voluntary", "skip", "stop", "agree"), "eighteen", "vaccine"),
        ):
            call = make_interview(lang)
            self.assertEqual(call.respond(yes), call.start())
            self.assertEqual(call.stage, "consent")
            for cue in cues:
                self.assertIn(cue, call.start())
            self.assertIsNone(call.result()["consent"])
            self.assertIn(age, call.respond(yes))
            self.assertEqual(call.stage, "age")
            self.assertIs(call.result()["consent"], True)
            self.assertIsNone(call.result()["eligible"])
            self.assertIn(vaccine, call.respond(yes))
            self.assertEqual(call.stage, "perception")
            self.assertIs(call.result()["eligible"], True)

    def test_complete_journeys_are_independent_and_only_release_copies_at_the_end(self):
        calls = {lang: make_interview(lang) for lang in SCRIPTS}
        for i, stage in enumerate(STAGES):
            for lang, call in calls.items():
                self.assertEqual(call.stage, stage)
                self.assertFalse(call.done)
                self.assertEqual(call.result()["status"], "in_progress")
                self.assertEqual(call.result()["answers"], {})
                self.assertEqual(call.result()["themes"], [])
                self.assertTrue(call.start())
                prompt = call.respond(SCRIPTS[lang][i])
                self.assertTrue(prompt)
                self.assertLessEqual(len(prompt), 500)
                self.assertNotIn(SCRIPTS[lang][i], prompt)
        for lang, call in calls.items():
            self.assertTrue(call.done)
            result = call.result()
            expected = dict(status="completed", consent=True, eligible=True,
                            answers=dict(zip(STAGES[2:], SCRIPTS[lang][2:])),
                            themes=["pain", "fear", "trust", "health workers"])
            self.assertEqual(result, expected)
            result["themes"].clear()
            result["answers"].clear()
            self.assertEqual(call.respond("stop"), "")
            self.assertEqual(call.result(), expected)

    def test_explicit_whole_consent(self):
        for lang, choices in (
            ("pt", ("SIM!", "Sim, eu aceito.", "Concordo", "Aceito participar", "Sim, sem problema.",
                    "Eu concordo em participar da entrevista.", "Quero participar")),
            ("en", ("YES!", "Yes, I do", "I consent.", "I agree", "Yes, no problem.", "I agree to take part.",
                    "Yes, I want to participate.")),
        ):
            for text in choices:
                with self.subTest(text=text):
                    call = interview(lang, text)
                    self.assertEqual(call.stage, "age")
                    self.assertIs(call.result()["consent"], True)
                    self.assertIsNone(call.result()["eligible"])

    def test_ambiguous_consent_is_not_permission(self):
        for lang, cases in (
            ("pt", ("Sim?", "Sim...", "Sim, mas", "Sim, se...", "Sem problema", "Não sei", "Ela disse sim",
                    "Tenho 18 anos.", "Talvez", "yes", "Aceito se puder", "Sim, tenho dezoito anos")),
            ("en", ("Yes?", "Yes…", "Yes but", "I agree if", "No problem", "I'm not sure", "She said yes",
                    "I'm 18", "Maybe", "sim", "Yes, if I can", "Yes, I'm eighteen")),
        ):
            for text in (*cases, "", "…", "um", "ok", "[noise]"):
                with self.subTest(text=text):
                    call = interview(lang)
                    opening = call.start()
                    retry = call.respond(text)
                    self.assertTrue(retry.endswith(opening))
                    self.assertLessEqual(len(retry), 500)
                    self.assertEqual(call.stage, "consent")
                    self.assertIsNone(call.result()["consent"])
                    call.respond(text)
                    self.assertStopped(call, "unconfirmed")

    def test_refusal_overrides_agreement(self):
        for lang, cases in (
            ("pt", ("Não.", "Nao, obrigado!", "Sim, não aceito", "Não, eu não aceito participar.",
                    "Sim, mas não quero participar.", "Sim, mas sem gravação.", "Sim, não grave minha voz")),
            ("en", ("No.", "No, thanks!", "Yes, no", "No, I do not agree to participate.",
                    "Yes, but I don't want to participate", "Yes, but no recording", "Yes. Don't record me.")),
        ):
            for text in cases:
                with self.subTest(text=text):
                    call = interview(lang, text)
                    self.assertStopped(call, "declined")
                    self.assertIs(call.result()["consent"], False)
                    self.assertIsNone(call.result()["eligible"])

    def test_age_reports_in_words_and_digits(self):
        for lang, cases in (
            ("pt", ("18", "Dezoito", "Tenho 18 anos.", "Sim, tenho mais de dezoito anos", "Sou maior de idade",
                    "Sim, eu tenho trinta e dois anos.", "Tenho noventa e nove anos", "Já completei dezoito anos",
                    "Eu tenho 25 anos.", "Sou maior de 18", "Sim, eu tenho.")),
            ("en", ("18", "Eighteen", "I'm 18.", "Yes, I'm over eighteen", "I am an adult", "Yes, I am.",
                    "I’m twenty-five years old.", "I just turned eighteen.", "I'm ninety-nine years old.",
                    "I am 25 years old.", "I'm eighteen or over.")),
        ):
            for text in cases:
                with self.subTest(text=text):
                    call = interview(lang, SCRIPTS[lang][0], text)
                    self.assertEqual(call.stage, "perception")
                    self.assertIs(call.result()["eligible"], True)

    def test_ambiguous_or_unrelated_ages_never_confirm(self):
        for lang, cases in (
            ("pt", ("Meu irmão tem 25 anos", "18 amanhã", "Eu tinha 18 anos", "Tenho trinta e", "Sim, mas",
                    "Não sei", "Aceito participar", "Tenho 18 ou 17 anos", "Farei dezoito anos amanhã", "Eu tenho")),
            ("en", ("My sister is 25", "18 tomorrow", "I was eighteen", "I'm twenty something", "Yes, but",
                    "I don't know", "I agree", "I am 18 or 17", "I am")),
        ):
            for text in (*cases, "18?", "18...", "-18", "+18", "18/20", "2026", "120", ""):
                with self.subTest(text=text):
                    call = interview(lang, SCRIPTS[lang][0], text, text)
                    self.assertIsNot(call.result()["eligible"], True)
                    self.assertStopped(call, "unconfirmed")

    def test_minor_at_age_gate(self):
        for lang, cases in (
            ("pt", ("Não", "Sim, 17", "Quinze anos", "Dezesseis", "Tenho dezessete anos.", "Menor de idade")),
            ("en", ("No", "Yes, 17", "Fifteen years old", "Sixteen", "I'm seventeen.", "Under eighteen")),
        ):
            for text in (*cases, *map(str, range(18))):
                with self.subTest(text=text):
                    call = interview(lang, SCRIPTS[lang][0], text)
                    self.assertStopped(call, "ineligible")
                    self.assertIs(call.result()["eligible"], False)

    def test_minor_corrects_age_even_during_last_turn(self):
        for lang, cases in (
            ("pt", ("Na verdade tenho 17 anos.", "Sim, só tenho dezesseis anos", "Ainda não fiz 18 anos",
                    "Tenho 20 anos, desculpe, eu tenho quinze anos.", "Tenho menos de dezoito anos.",
                    "Sou menor de idade", "Não sou maior de idade.", "Tenho apenas catorze anos",
                    "Sou de menor", "Tenho 17, na verdade.", "Ainda não completei dezoito anos")),
            ("en", ("Actually I'm 17.", "Yes, I'm only sixteen", "I haven't turned 18 yet",
                    "I am 20, sorry, I’m fifteen years old.", "I'm under eighteen", "I'm a minor.",
                    "I'm not an adult.", "I am still fourteen years old.", "I'm underage.",
                    "I have not yet turned eighteen", "I will be 18 next week")),
        ):
            for i in range(len(STAGES)):
                for text in cases:
                    with self.subTest(stage=STAGES[i], text=text):
                        call = interview(lang, *SCRIPTS[lang][:i], text)
                        self.assertStopped(call, "ineligible")
                        self.assertIs(call.result()["eligible"], False)

    def test_other_ages_and_vaccine_opinions_are_answers(self):
        for lang, cases in (
            ("pt", ("Minha filha tem dezessete anos", "Tenho um filho de 15 anos", "Quando eu tinha 16 anos",
                    "Não quero tomar vacina", "Recuso a vacinação", "Não concordo com vacinas.",
                    "A vacina serve para proteger a família", "As vacinas ajudam a parar a doença")),
            ("en", ("My son is seventeen", "I have a 15-year-old", "When I was 16", "I don't want a vaccine",
                    "I refuse vaccination", "I don't agree with vaccines.", "Vaccines help stop the spread",
                    "I'm one of those people who trusts doctors.", "Vaccines stop infections.")),
        ):
            for text in cases:
                with self.subTest(text=text):
                    turns = SCRIPTS[lang]
                    call = interview(lang, *turns[:2], text, *turns[3:])
                    self.assertEqual(call.result()["status"], "completed")
                    self.assertEqual(call.result()["answers"]["perception"], text)

    def test_stop_withdraw_or_refuse_recording_at_any_stage(self):
        for lang, cases in (
            ("pt", ("Pare!", "Eu quero parar.", "Quero encerrar a entrevista.", "Não quero mais participar",
                    "Não quero continuar", "Eu retiro meu consentimento.", "Revogo a minha autorização.",
                    "Apague minhas respostas", "Não grave minha voz", "Não me grave", "Não quero ser gravado",
                    "Não quero tomar vacina. Vamos parar.", "Penso em dor, mas agora quero encerrar.",
                    "Eu me recuso a continuar", "Quero me retirar", "Não quero mais responder",
                    "Quero retirar o meu consentimento", "Não quero que guarde meus dados", "Para tudo!")),
            ("en", ("Stop!", "I want to stop.", "Please end the interview.", "I don't want to participate",
                    "I don’t want to continue.", "I withdraw my consent", "I revoke my consent.",
                    "Delete my answers", "Please don't record my voice", "Do not save this.", "Erase it all",
                    "I refuse vaccination. Stop.", "I think about pain, but now I want to stop.",
                    "I refuse to participate.", "End interview.", "Withdraw consent", "I want to end now.",
                    "I don't want to answer any more questions", "I no longer want to continue.")),
        ):
            for i in range(len(STAGES)):
                for text in cases:
                    with self.subTest(stage=STAGES[i], text=text):
                        call = interview(lang, *SCRIPTS[lang][:i], text)
                        self.assertStopped(call, "withdrawn" if i else "declined")
                        self.assertIs(call.result()["consent"], False)

    def test_one_retry_per_question_including_silence_and_explicit_repeat(self):
        for lang, repeat in (("pt", "Pode repetir a pergunta?"), ("en", "Could you repeat the question?")):
            call = interview(lang)
            for i, text in enumerate(SCRIPTS[lang]):
                with self.subTest(lang=lang, stage=STAGES[i]):
                    prompt = call.start()
                    self.assertEqual(call.respond(repeat), prompt)
                    self.assertEqual(call.stage, STAGES[i])
                    call.respond(text)
                    stopped = interview(lang, *SCRIPTS[lang][:i], "", repeat)
                    self.assertStopped(stopped, "unconfirmed" if i < 2 else "incomplete")
            self.assertEqual(call.result()["status"], "completed")

    def test_confirmation_can_follow_one_clarification_per_gate(self):
        for lang, turns in SCRIPTS.items():
            call = interview(lang, "...", turns[0], "?", turns[1])
            self.assertEqual(call.stage, "perception")
            self.assertIs(call.result()["consent"], True)
            self.assertIs(call.result()["eligible"], True)

    def test_controls_require_the_whole_utterance_but_stop_takes_priority(self):
        for lang, repeat, skip, text, stop in (
            ("pt", "Repita, por favor", "Pode pular essa?", "Pular doses me dá medo.", "Por favor, pare!"),
            ("en", "Could you please repeat that?", "Skip this one", "I never skip doses.", "Please stop!"),
        ):
            call = interview(lang, *SCRIPTS[lang][:2])
            prompt = call.start()
            self.assertEqual(call.respond(repeat), prompt)
            call.respond(text)
            self.assertEqual(call.stage, "probe")
            call.respond(skip)
            self.assertEqual(call.stage, "information")
            call.respond(skip + " " + stop)
            self.assertStopped(call, "withdrawn")

    def test_skip_never_bypasses_gates_and_skips_dependent_probe(self):
        for lang, cases in (
            ("pt", ("Pular esta pergunta.", "Próxima", "Pode pular?", "Prefiro não responder.", "Pule, por favor")),
            ("en", ("Skip this question.", "Next", "Can I skip?", "I prefer not to answer.", "Please skip")),
        ):
            for skip in cases:
                with self.subTest(skip=skip):
                    turns = SCRIPTS[lang]
                    self.assertStopped(interview(lang, skip), "unconfirmed")
                    self.assertStopped(interview(lang, turns[0], skip), "unconfirmed")
                    call = interview(lang, *turns[:2], skip)
                    self.assertEqual(call.stage, "information")
                    call.respond(skip)
                    self.assertEqual(call.stage, "closing")
                    call.respond(skip)
                    self.assertEqual(call.result()["status"], "completed")
                    self.assertEqual(call.result()["answers"], {})
                    call = interview(lang, *turns[:3], skip, skip, skip)
                    self.assertEqual(call.result()["answers"], {"perception": turns[2]})

    def test_restate_age_and_medical_advice_not_kept_as_answers(self):
        for lang, advice, cue in (("pt", "Devo me vacinar?", "orientações médicas"),
                                  ("en", "Should I get vaccinated?", "medical advice")):
            turns = SCRIPTS[lang]
            call = interview(lang, *turns[:2])
            self.assertEqual(call.respond(turns[1]), call.start())
            self.assertEqual(call.stage, "perception")
            call.respond(turns[2])
            probe = call.start()
            reply = call.respond(advice)
            self.assertIn(cue, reply)
            self.assertTrue(reply.endswith(probe))
            self.assertEqual(call.stage, "probe")
            for text in turns[3:]:
                call.respond(text)
            self.assertEqual(call.result()["answers"], dict(zip(STAGES[2:], turns[2:])))

    def test_probes_and_themes_use_the_same_mentions_not_sentiment(self):
        for lang, text, cue, topic in (
            ("pt", "  Não tenho DOR.  ", "dor", "pain"), ("en", "It doesn't hurt.", "pain", "pain"),
            ("pt", "Medo", "medo", "fear"), ("en", "I'm afraid", "fear", "fear"),
            ("pt", "Desconfiança", "confiança", "trust"), ("en", "I distrust them", "trust", "trust"),
            ("pt", "O preço", "preço", "cost"), ("en", "It's expensive", "cost", "cost"),
            ("pt", "Proteger a família", "proteção", "protection"), ("en", "It protects", "protection", "protection"),
            ("pt", "Efeitos colaterais", "efeitos colaterais", "side effects"),
            ("en", "Side-effects", "side effects", "side effects"),
            ("pt", "A enfermeira", "profissionais de saúde", "health workers"),
            ("en", "The nurses", "health workers", "health workers"),
            ("pt", "Não sei", "gostaria de saber", None), ("en", "I don't know", "like to know", None),
            ("pt", "Corredor", "pensar nisso", None), ("en", "A painting", "brought that", None),
        ):
            with self.subTest(lang=lang, text=text):
                call = interview(lang, *SCRIPTS[lang][:2])
                self.assertIn(cue, call.respond(text))
                self.assertEqual(call.stage, "probe")
                for _ in range(3):
                    call.respond(text)
                self.assertEqual(call.result()["answers"]["perception"], text)
                self.assertEqual(call.result()["themes"], [topic] if topic else [])

    def test_pain_precedes_fear_and_follow_up_can_be_interrupted(self):
        for lang, text, cue, stop in (
            ("pt", "Tenho medo da dor da vacina.", "dor", "Eu quero parar."),
            ("en", "I am afraid of the pain.", "pain", "I want to stop."),
        ):
            call = interview(lang, *SCRIPTS[lang][:2])
            self.assertIn(cue, call.respond(text))
            self.assertEqual(call.stage, "probe")
            self.assertTrue(call.respond(stop))
            self.assertStopped(call, "withdrawn")
