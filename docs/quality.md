# Quality and limitations

Use this application to demonstrate a local interview, not to collect human research data. The safest way to stop is Ctrl+C. If you need to verify the behavior yourself, start with the [acceptance checks](acceptance.md).

## Why the original 27 passing tests were insufficient

Two independent reviews ran against v1.0.0. Gemini 4 Neon exercised language and recognition, including synthetic speech through the actual models. Claude Opus 5.5 drove the real audio clock, voice detector and dialogue with prerecorded speech and controlled model responses. We reran their examples rather than treating a review comment as proof.

The original seven-case audio comparison gave **5 passes and 2 failures**. In both failures the application saved a call that it should have discarded:

- The participant corrected their age after the interview had begun: *Nakokisi naino mbula zomi na mwambe te*. The recognizer transcribed it accurately but the dialogue policy failed to invalidate the earlier eligibility check.
- A spoken *Naboyi* (I refuse) was transcribed as *na boyi*. It was treated as an answer rather than a withdrawal.

The test now checks the exit code, the reason for stopping and the entire output directory. An unrelated failure with no files does not pass. The positive case also checks that the first two exchanges are absent from the saved transcript. This is deliberate: retaining a recording of somebody who has not yet consented or established eligibility is not a QA requirement.

## Decisions from the review

| Challenge | Decision |
| --- | --- |
| The participant disagrees with vaccination | Do not confuse a view on vaccines with refusal to take part. Exercise both negative opinions and direct requests to stop. |
| An adult states an age in words | Recognize complete self-reports in Lingala and French. Do not grant eligibility just because a number appears somewhere in an answer. |
| A consent phrase is unclear | Never turn a phonetic near-match into permission. For example, *ye nandimi* is not an explicit first-person agreement. |
| A person says *Te, tosukisa* at the end | This could mean they want to stop. Err on the side of not retaining the interview, even though this loses some ordinary farewells. |
| The respondent mentions trust | Count subject mentions, not opinions. Hearing a word associated with trust does not establish that a person supports vaccination. |
| Short control words are misheard | Test longer spoken commands and document them. Short French imperatives can fail even in quiet synthetic speech. |

## Version 1.1.0 results

- **52/52 tests** in Docker with the speech checkpoints enabled and networking disabled. The [seven real-time WAV calls](acceptance.md) passed **7/7**, including both cases that saved records in error on 1.0.0. All six negative calls left empty output directories.
- **15/15 additional dialogue cases** passed on a second set of handwritten cases covering mixed-language age corrections, objections to recording, and opinions about vaccination. This is a regression set, not a statistical estimate.
- A separate virtual PortAudio check on the turn-taking fix preserved a participant answer across 900 ms of silence. A subsequent interruption stopped playback 64 ms after detection. This used a private audio device, not a physical headset.
- The shipped [sample](../sample/call.json) has four answers, six latency measurements and a follow-up interrupted at 62.880 s. The verifier compares the actual waveform with the participant audio.

### Why the raw review scripts are not all green

The original Opus reproducer went from 1/12 to 10/12. Two expectations were rejected: retaining consent/age recordings and saving on a supposed thank-you for which the stub supplied no recognized courtesy. Separate checks used actual speech recognition on a thank-you and a withdrawal during the goodbye. Only the thank-you allowed saving.

The first Neon script went from 0/18 to 14/18. Two checks expect *Te, tosukisa* to save the call. A third expects approval from *ye nandimi*, an ambiguous transcription. The last assumes that short spoken commands always transcribe correctly. In the rerun, *Toleka*, *Oui, j’accepte*, *Je passe* and *Arrêtez* still produced unreliable hypotheses. The application does not silently turn those unclear words into consent. Use the [longer spoken controls](../README.md#spoken-controls) or Ctrl+C.

## Limits of the evidence

The audio tests use fictional, synthetic speech and local CPU inference. They are not a measure of accuracy, safety or linguistic quality for human speakers. There is no claim of exhaustive phrase coverage. A recognizer can drop a negation, an age or a stop request. The policy depends on the resulting text. A response after the initial checks may itself contain identifying information. Files supplied by the operator are never erased by the program.

For any field study, a fluent reviewer must evaluate the questions and recordings. Independently validate consent, age checks, objections, dialects, possible French switches and noise conditions. A human operator should be able to end a session and prevent retention regardless of recognition. Define restricted access, deletion and review procedures separately.
