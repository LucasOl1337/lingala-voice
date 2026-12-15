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

## Limits of the evidence

The audio tests use fictional, synthetic speech and local CPU inference. They are not a measure of accuracy, safety or linguistic quality for human speakers. There is no claim of exhaustive phrase coverage. A recognizer can drop a negation, an age or a stop request. The policy depends on the resulting text. A response after the initial checks may itself contain identifying information. Files supplied by the operator are never erased by the program.

For any field study, a fluent reviewer must evaluate the questions and recordings. Independently validate consent, age checks, objections, dialects, possible French switches and noise conditions. A human operator should be able to end a session and prevent retention regardless of recognition. Define restricted access, deletion and review procedures separately.
