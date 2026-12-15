"""Exercise final ASR hypotheses through the public interview contract."""

import os
import unittest

from lingala.dialogue import Interview


def interview(*turns):
    call = Interview()
    call.start()
    for text in turns:
        call.respond(text)
    return call


class TestDialogue(unittest.TestCase):
    def assert_closed_without_data(self, call):
        self.assertTrue(call.done)
        result = call.result()
        self.assertNotEqual(result["status"], "completed")
        self.assertEqual(result["answers"], {})
        self.assertEqual(result["themes"], [])
        self.assertEqual(call.respond("Ee, nandimi."), "")
        self.assertEqual(call.result(), result)

    def test_disclosure_before_two_independent_gates(self):
        call = Interview()
        opening = call.start()
        for word in ("Mbote", "bolukiluki", "bolingi", "bomba", "ordinatere", "Ondimi"):
            self.assertIn(word, opening)
        self.assertEqual(call.stage, "consent")
        self.assertIsNone(call.result()["consent"])
        self.assertIsNone(call.result()["eligible"])
        self.assertIn("mbula zomi na mwambe", call.respond("Ɛɛ, nandimi!"))
        self.assertEqual(call.stage, "age")
        self.assertIs(call.result()["consent"], True)
        self.assertIsNone(call.result()["eligible"])
        self.assertIn("okanisaka nini", call.respond("Nazali na mbula ntuku mibale."))
        self.assertEqual(call.stage, "perception")
        self.assertIs(call.result()["eligible"], True)
        self.assertEqual(call.result()["answers"], {})

    def test_unsolicited_yes_does_not_bypass_disclosure(self):
        call = Interview()
        self.assertIn("Mbote", call.respond("oui"))
        self.assertIsNone(call.result()["consent"])

    def test_refusals_override_agreement(self):
        for text in ("Te.", "Te, nandimi te", "Ee, nandimi te.", "Non merci", "Naboyi",
                     "Oui, mais pas d’enregistrement", "Nandimi, mais je refuse de participer",
                     "Ee, likambo te. Nandimi te.", "Te, likambo te", "Oui, pas de problème. Stop!",
                     "Oui, pas de problème, mais pas d'enregistrement"):
            with self.subTest(text=text):
                call = interview(text)
                self.assertIs(call.result()["consent"], False)
                self.assertIsNone(call.result()["eligible"])
                self.assert_closed_without_data(call)

    def test_consent_with_reassurance_requires_explicit_agreement(self):
        for text in ("Ee, likambo te.", "Nandimi, likambo te.", "Ɛɛ, nandimi, likambo te!",
                     "Oui, pas de problème."):
            with self.subTest(text=text):
                call = interview(text)
                self.assertEqual(call.stage, "age")
                self.assertIs(call.result()["consent"], True)
                self.assertIsNone(call.result()["eligible"])

    def test_ambiguous_consent_is_not_yes(self):
        for text in ("", "…", "Euh", "ok", "oui?", "oui...", "oui mais", "e", "nandi", "nandimite",
                     "ye nandimi", "wi accept", "Nayebi te", "Je ne sais pas", "Likambo te", "Pas de problème",
                     "Ee, likambo te?", "Oui, pas de problème...", "Oui, pas de problème si...",
                     "Ee, peut-être", "Nandimi soki...", "J’ai 18 ans", "Elle a dit oui"):
            with self.subTest(text=text):
                call = interview(text)
                self.assertEqual(call.stage, "consent")
                self.assertIsNone(call.result()["consent"])
                self.assertNotIn("okanisaka nini", call.respond("Je ne sais pas"))
                self.assert_closed_without_data(call)

    def test_one_clarification_per_gate(self):
        call = interview("Mmm", "Oui, j’accepte", "Je réfléchis", "Ee, nakokisi")
        self.assertEqual(call.stage, "perception")
        self.assert_closed_without_data(interview("", ""))
        self.assert_closed_without_data(interview("oui", "zongela", "pardon"))

    def test_adult_self_reports(self):
        for text in ("18", "oui", "Ee", "J’ai dix-huit ans", "Oui, j'ai 19 ans.", "35 ans",
                     "Nazali na mbula zomi na mwambe", "Ee, nazali na mbula 18", "Je suis majeure"):
            with self.subTest(text=text):
                self.assertEqual(interview("Oui, nandimi", text).stage, "perception")

    def test_asr_tens_require_the_whole_age_statement(self):
        for tens in ("tuku mibale", "ntuku misato"):
            call = interview("nandimi kosangana", "nazali na mbula " + tens)
            self.assertEqual(call.stage, "perception")
            for age in (tens, "nazali na mbona " + tens, "nazali na mbula " + tens + " te",
                        "te nazali na mbula zomi na nsambo", "nazali na mbula zomi na sambo"):
                with self.subTest(age=age):
                    self.assert_closed_without_data(interview("nandimi kosangana", age, age))

    def test_complete_spoken_adult_ages(self):
        for age in ("Nasili kokokisa", "Ee, nasili kokokisa mbula zomi na mwambe",
                    "Nazali na mbula ntuku misato na mitano", "Nazali na mbula tuku mibale na moko",
                    "Naza na mbula tuku mibale na mitano", "Nazali na mbula ntuku motoba",
                    "Nazali na mbula ntuku nsambo", "Naza na mbula ntuku libwa na mwambe",
                    "J’ai vingt-cinq ans", "J’ai trente-cinq ans", "J'ai trente ans",
                    "Oui, j'ai quarante et un ans", "J'ai soixante ans", "J'ai soixante et onze ans",
                    "J'ai quatre-vingts ans", "J'ai quatre-vingt-dix-sept ans", "J'ai septante ans"):
            with self.subTest(age=age):
                call = interview("Oui", age)
                self.assertEqual(call.stage, "perception")
                self.assertIs(call.result()["eligible"], True)

    def test_incomplete_or_contradictory_spoken_ages_never_confirm(self):
        for age in ("Nasili kokokisa?", "Nasili kokokisa te", "Nasili kokokisa mbula",
                    "tuku mibale na moko", "mbula ntuku misato na mitano", "Naza na mbula tuku moko",
                    "Nazali na mbula ntuku misato na", "Nazali na mbula ntuku misato na mitano te",
                    "trente-cinq", "J'ai trente-cinq", "Mon frère a trente-cinq ans", "J'ai trente et ans",
                    "J'ai vingt-cinq ans?", "J'ai trente-cinq ans ou seize", "Je n'ai pas trente ans"):
            with self.subTest(age=age):
                call = interview("Oui", age, age)
                self.assertIsNot(call.result()["eligible"], True)
                self.assert_closed_without_data(call)

    def test_restate_age_once_without_answering_the_perception_question(self):
        for age in ("Nazali na mbula ntuku misato na mitano", "J'ai trente-cinq ans", "Oui, j'ai 19 ans"):
            with self.subTest(age=age):
                call = interview("Nandimi", age, age)
                self.assertEqual(call.stage, "perception")
                self.assertIs(call.result()["eligible"], True)
                self.assert_closed_without_data(interview("Nandimi", age, age, age))
                opinion = age + " et je pense à la protection de mes enfants"
                for text in (opinion, age, "maman", "matondi"):
                    call.respond(text)
                self.assertEqual(call.result()["answers"]["perception"], opinion)
                self.assertEqual(call.result()["answers"]["probe"], age)
        for text in ("Oui", "18", "Mon enfant a 19 ans"):
            self.assertEqual(interview("Oui", "Oui", text).stage, "probe")

    def test_under_18_and_late_corrections_close_immediately(self):
        for text in ("Te", "Non", "17", "J'ai dix-sept ans", "Oui, j’ai 17 ans",
                     "Mbula zomi na motoba", "Oui, seize ans", "zomi na misato", "Oui, j'ai encore 17 ans",
                     "Nazali na mbula zomi na nsambo", "Nakokisi mbula 18 te", "Je suis mineure"):
            with self.subTest(text=text):
                call = interview("Nandimi", text)
                self.assert_closed_without_data(call)
                self.assertIs(call.result()["eligible"], False)
        for turns in ([], ["oui", "oui", "Nabangaka pasi."]):
            self.assert_closed_without_data(interview(*turns, "En fait, j'ai 16 ans."))

    def test_spoken_minor_reports_override_earlier_age(self):
        corrections = (
            "Nakokisi naino mbula zomi na mwambe te", "Nasili kokokisa mbula zomi na mwambe te",
            "Naza mwana", "Naza na mbula zomi", "Nazali na mbula zomi na mitano",
            "Nazali na mbula zomi na minei", "Nazali na mbula 18 te",
            "En fait, je n'ai pas dix-huit ans", "J'ai pas encore 18 ans", "J'ai que 17 ans",
            "J'ai quatorze ans", "En fait, j'ai quinze ans", "Je n'ai que onze ans",
            "J'ai 35 ans, pardon, j'ai dix-sept ans", "En fait, je suis encore mineur",
            "Pardon, naza na 16 ans", "Nakokisi naino 18 ans te", "Je n'ai même pas 18 ans",
            "Limbisa, nazali kaka na mbula zomi na motoba", "Naza na kaka quinze ans",
            "Je n'ai même pas encore dix-huit ans", "Nazali na mbula dix-sept",
            "J'ai seulement zomi na minei ans", "Je suis toujours mineure",
        )
        for text in corrections:
            for turns in ([], ["oui", "pasi"], ["oui", "pasi", "nadimi", "monganga"]):
                with self.subTest(text=text, turns=turns):
                    call = interview("Nandimi", *turns, text)
                    self.assertEqual(call.result()["status"], "ineligible")
                    self.assertIs(call.result()["eligible"], False)
                    self.assert_closed_without_data(call)

    def test_other_peoples_ages_do_not_end_the_interview(self):
        for text in ("Mon frère a quinze ans", "Mwana na ngai azali na mbula zomi na mitano",
                     "J'ai un enfant de 16 ans", "Naza na mwana ya mbula zomi na minei",
                     "Mon fils est encore mineur", "J'ai dix-neuf ans et ma sœur a 14 ans"):
            with self.subTest(text=text):
                call = interview("Nandimi", "oui", text)
                self.assertEqual(call.stage, "probe")

    def test_cannot_assume_age_from_a_number_or_a_skip(self):
        for text in ("Mon frère a 22 ans", "18 demain", "17 ou 18", "18?", "-18", "2020",
                     "Je vais avoir 18 ans", "mwa 18", "Je préfère ne pas le dire", "Nandimi",
                     "nazali na mbona tuku mibale"):
            with self.subTest(text=text):
                call = interview("Nandimi", text, text)
                self.assert_closed_without_data(call)
                self.assertIsNot(call.result()["eligible"], True)
        self.assert_closed_without_data(interview("toleka"))
        self.assert_closed_without_data(interview("oui", "je passe"))

    def test_follow_up_depends_on_what_was_mentioned(self):
        for text, cue in (("Nabangaka mangwele mpo na pasi.", "pasi"),
                          ("J'ai peur", "kobanga"), ("Le coût", "ntalo"),
                          ("Nayebi te", "koyeba nini"), ("Nayebi te mpenza", "koyeba nini"),
                          ("natielaka ndeko na ngai motema", "kotyela moto motema"),
                          ("Nazali na confiance na monganga", "motema"),
                          ("Je pense à l'école", "okanisa bongo")):
            with self.subTest(text=text):
                call = interview("oui", "ee")
                question = call.respond(text)
                self.assertIn(cue, question)
                self.assertEqual(call.stage, "probe")
                self.assertEqual(call.result()["answers"], {})
                self.assertEqual(call.respond("Répétez s’il vous plaît"), question)

    def test_raw_answers_not_templates_and_topics_not_sentiment(self):
        answers = {
            "perception": "  Je n’ai PAS peur.  ",
            "probe": "Ndeko na ngai ayokaki pasi na loboko.",
            "information": "Natyelaka monganga na ngai motema. Il m’écoute.",
            "closing": "Pasi",
        }
        call = interview("Oui", "Ee")
        for stage, text in answers.items():
            self.assertEqual(call.stage, stage)
            reply = call.respond(text)
        self.assertIn("Tikala malamu", reply)
        self.assertTrue(call.done)
        result = call.result()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["answers"], answers)
        self.assertEqual(result["themes"], ["fear", "pain", "trust", "health workers"])
        result["answers"].clear()
        self.assertEqual(call.result()["answers"], answers)

    def test_trust_in_sample_asr_spelling(self):
        answer = "nateyelaka monganga motema ou centre de sante"
        call = interview("oui", "ee", "pasi", "pasi", answer, "matondi")
        self.assertEqual(call.result()["answers"]["information"], answer)
        self.assertEqual(call.result()["themes"], ["pain", "trust", "health workers"])
        self.assertIn("motema", interview("oui", "ee").respond(answer))

    def test_topic_variants_and_boundaries(self):
        for text, expected in (
            ("Bato babangaka mangwele", ["fear"]), ("Nazokoka mpasi te", ["pain"]),
            ("Natyelaka motema na monganga", ["trust", "health workers"]),
            ("natielaka ndeko na ngai motema", ["trust"]),
            ("Les médecins et les infirmiers", ["health workers"]),
            ("Pour protéger mes enfants", ["protection"]), ("Ça coûte beaucoup", ["cost"]),
            ("Nzoto moto na fièvre sima ya mangwele", ["side effects"]),
            ("Fièvre avant le vaccin", []), ("Motema na ngai", []), ("Écouter", []),
        ):
            with self.subTest(text=text):
                call = interview("Nandimi", "oui", text, "ndeko", "maman", "matondi")
                self.assertEqual(call.result()["status"], "completed")
                self.assertEqual(call.result()["themes"], expected)

    def test_skip_first_question_also_skips_its_probe(self):
        call = interview("oui", "ee", "je passe")
        self.assertEqual(call.stage, "information")
        call.respond("toleka motuna oyo")
        call.respond("Je pense à mes parents.")
        self.assertEqual(call.result()["answers"], {"closing": "Je pense à mes parents."})
        self.assertEqual(call.result()["themes"], [])

    def test_asr_controls_require_a_whole_utterance(self):
        for command in ("ezongela", "arepete", "tolela", "je pas", "Zongela motuna"):
            with self.subTest(command=command):
                call = interview("oui", "ee", command)
                self.assertEqual(call.stage, "perception")
                call.respond("Toleka motuna oyo")
                self.assertEqual(call.stage, "information")
                self.assert_closed_without_data(interview("oui", command, command))
                self.assertEqual(interview("oui", "ee", command + " pasi").stage, "probe")
                self.assert_closed_without_data(interview("oui", "ee", command + " stop"))

    def test_possible_stop_misrecognition_cannot_be_saved_or_imply_consent(self):
        for turns in ([], ["oui"], ["oui", "ee", "pasi"], ["oui", "ee", "pasi", "ndeko", "maman"]):
            with self.subTest(turns=turns):
                call = interview(*turns, "amente")
                self.assert_closed_without_data(call)
                self.assertEqual(call.result()["status"], "unconfirmed")
                self.assertIsNone(call.result()["consent"])
        self.assertEqual(interview("oui", "ee", "amente pasi").stage, "probe")

    def test_no_medical_advice(self):
        for text in ("Dois-je me faire vacciner?", "Nasengeli kobatela bana na ngai?",
                     "Nasengeli kosala nini", "Nasengeli kozwa mangwele"):
            with self.subTest(text=text):
                call = interview("Nandimi", "18")
                reply = call.respond(text)
                self.assertIn("mpo na kopesa toli ya monganga te", reply)
                self.assertEqual(call.stage, "perception")
        self.assert_closed_without_data(interview("oui", "oui", "pasi", "", ""))

    def test_statement_about_protecting_family_is_not_an_advice_request(self):
        text = "Nasengeli kobatela bana na ngai"
        call = interview("Nandimi", "oui", text)
        self.assertEqual(call.stage, "probe")
        self.assertIn("kobatela", call.respond("Zongela"))
        for answer in ("ndeko", "maman", "matondi"):
            call.respond(answer)
        self.assertEqual(call.result()["answers"]["perception"], text)

    def test_withdrawal_before_and_after_answering(self):
        for stop in ("Tika!", "Nalingi kokoba te", "Stop merci", "Je veux arrêter.",
                     "Nalingi lisusu te", "Effacez tout", "Je retire mon accord, merci.",
                     "Nalingi kokoba lisolo oyo te", "Nalingi kosolola na yo te", "Naboyi kokoba",
                     "Naboyi lisolo oyo", "Tobomba yango te", "Bomba mongongo na ngai te",
                     "Je refuse de continuer", "Je ne consens plus", "Je ne suis plus d'accord",
                     "Je n'accepte plus", "Je ne veux plus d'enregistrement", "Te, tosukisa",
                     "Nalingi kotika lisolo", "nalingi kotikali solo", "nalingi kotikalisolo",
                     "na boyi", "na ndimi te", "je retire monaccord", "Pasi. Naboyi", "Pasi. Je refuse",
                     "Nalingi te mangwele. Tika!", "Je veux plus d'informations mais je me retire"):
            for turns in ([], ["oui", "pasi"], ["oui", "pasi", "pasi", "monganga"]):
                with self.subTest(stop=stop, turns=turns):
                    call = interview("Nandimi", *turns, stop)
                    self.assertEqual(call.result()["status"], "withdrawn")
                    self.assertIs(call.result()["consent"], False)
                    self.assert_closed_without_data(call)

    def test_vaccine_answers_are_not_withdrawals(self):
        for text in ("Nalingi te mangwele", "Nandimi te mangwele", "Natiki kobanga",
                     "Le vaccin aide à arrêter la maladie", "Je veux plus d'informations",
                     "Je ne suis pas d'accord avec les vaccins", "Je refuse la vaccination",
                     "Je ne veux plus de vaccins", "Naboyi mangwele",
                     "Minganga basengeli kobomba makambo ya mangwele te"):
            with self.subTest(text=text):
                call = interview("Nandimi", "oui", text, "pasi", "monganga", "matondi")
                self.assertEqual(call.result()["status"], "completed")
                self.assertEqual(call.result()["answers"]["perception"], text)
                self.assert_closed_without_data(interview(text, text))

    def test_recording_refusal_overrides_prior_yes_and_vaccine_opinion(self):
        for text in ("N'enregistrez pas mes réponses.", "Supprimez mon enregistrement.",
                     "Bokobomba mongongo na ngai te.", "Nakokoba lisusu te.",
                     "Nalingi continuer lisusu te.", "Oui, merci, mais ne m'enregistrez pas.",
                     "Nandimi, mais ne gardez rien.", "Ne les conservez plus.",
                     "Ne m’enregistre jamais", "Nalingi lisusu participer te",
                     "Je ne suis pas d'accord avec les vaccins. Effacez ma voix.",
                     "Naboyi mangwele, bokobomba biyano na ngai te"):
            for turns in ([], ["oui", "oui", "pasi", "pasi", "maman"]):
                with self.subTest(text=text, turns=turns):
                    call = interview(*turns, text)
                    self.assertEqual(call.result()["status"], "withdrawn" if turns else "declined")
                    self.assertIs(call.result()["consent"], False)
                    self.assert_closed_without_data(call)

    @unittest.skipUnless(os.environ.get("LINGALA_TEST_MODELS") == "1", "requires cached speech models")
    def test_spoken_controls_with_offline_recognizer(self):
        import torch

        from lingala.speech import Speech

        speech = Speech()
        call = interview()
        for text, stage in (("Nandimi kosangana.", "age"), ("Nasili kokokisa.", "perception"),
                            ("Zongela motuna.", "perception"), ("Toleka motuna oyo.", "information"),
                            ("Nalingi kokoba te.", "done")):
            with torch.random.fork_rng(devices=[]):
                torch.manual_seed(7)
                pcm = speech.synthesize(text)
            heard = speech.transcribe(bytes(6_400) + pcm + bytes(5_120))  # 200/160 ms of silence
            call.respond(heard)
            self.assertEqual(call.stage, stage, (text, heard))
        self.assertEqual(call.result()["status"], "withdrawn")
        self.assert_closed_without_data(call)
