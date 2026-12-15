# Lingala voice interview

A local Python and Pipecat interviewer asks how people think about vaccines. The participant can answer in their own words, skip a question, speak over the interviewer or stop. The interview stays in Lingala, with limited support for French in the answers.

[Watch the walkthrough](https://github.com/LucasOl1337/lingala-voice/releases/tag/v1.0.0) · [Read the sample call](sample/call.json)

## What to listen for

The interviewer explains participation and local recording, asks for verbal consent, then asks **“Osili kokokisa mbula zomi na mwambe?”** (Have you turned 18?). It asks about vaccines only after two separate affirmative answers. Age is self-reported, not verified against an identity document.

The first open question is **“Soki oyoki liloba mangwele, okanisaka nini?”** (What comes to mind when you hear the word vaccines?). Listen for the follow-up. If the participant mentions *pasi* (pain), the interviewer asks what brought that to mind. After the follow-up it asks about trusted information sources, invites a final thought and thanks the participant.

## Why this design

- **Local audio instead of a phone or browser service.** The same interview can run against WAV input on a machine without a sound card. No phone number, web app or hosted speech API is needed.
- **Separate listening from playback.** Waiting for a full transcription before stopping a prompt would talk over the participant. Voice activity can cut playback first. A transcript is needed only to decide what to say next.
- **A small, explicit dialogue policy.** A finite set of prompts makes the consent and eligibility rules testable. Answers are open-ended. The policy selects a probe based on what it heard instead of generating medical explanations or advice. [Read the prompts and branching rules](lingala/dialogue.py).
- **Keep the evidence.** The record keeps the recognizer's words, even when imperfect. A theme is a topic mention, not a judgment about vaccine acceptance. Check it against the transcript and audio before drawing conclusions.

## Scope and data handling

This is an engineering demonstration with synthetic speech. It does not establish accuracy for native speakers, regional varieties, noisy rooms or sustained French conversation. Recognition errors can affect even a yes/no decision. Before a study, have fluent Lingala speakers review the prompts and recordings, measure false accepts and refusals on representative audio, and arrange ethics review, secure storage and a deletion policy.

Use fictional answers. A voice recording can identify a person. Local files are not anonymized or encrypted by the application. Do not commit recordings or transcripts from real people.
