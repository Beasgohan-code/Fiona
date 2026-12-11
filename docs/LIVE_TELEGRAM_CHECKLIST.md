# Staging checklist: live Telegram command delivery

Unit tests validate extraction/fallback behavior with fake messages; they do not
prove Telegram delivered a real update, that a bot has the required group
permissions, or that MongoDB persisted the record. Run this checklist in a
private staging group with disposable content after deploying the candidate
build. Do not use production user content or expose bot/database credentials.

1. **Confirm the deployed build and group setup.** Verify the candidate revision
   is running, the bot is present, and the group admin has the permissions
   required by the Notes & Filters module. If privacy mode or command parsing
   is uncertain, address the bot explicitly as `/save@BotUsername` or
   `/filter@BotUsername`.
2. **Save and fetch plain text.** Post a disposable message containing literal
   markup-like text such as `<b>literal & characters</b>`. Reply to it with
   `/save arena-audit-check`, then run `/get arena-audit-check`. Confirm the
   returned text is literal (not interpreted as HTML). Remove the note with
   `/clear arena-audit-check`.
3. **Save and fetch media.** Post a disposable photo with a caption, reply with
   `/save arena-audit-photo`, then `/get arena-audit-photo`. Confirm both the
   media and caption are returned. Remove the note with `/clear
   arena-audit-photo`.
4. **Verify the keyword filter.** Reply to a disposable text or media message
   with `/filter arena-audit-keyword`. Have a second test account send the
   exact keyword and confirm the saved response is delivered. Remove it with
   `/stopfilter arena-audit-keyword`.
5. **Record the result.** Note the deployment revision, group type, test
   variants, whether the command was addressed explicitly, and the outcome.
   If a command gets no response, check Telegram bot privacy/admin settings,
   command addressing, the merged-module startup log, and the group command's
   handler/permission path before concluding the code is at fault.

For reply failures, also test `/download@BotUsername` as a reply to a public
link and `/ask@BotUsername` as a reply to text (with `/chatbot on` and a
configured provider). Test a plain reply to the bot separately. Telegram
may route replies to another privacy-enabled bot instead; disabling Group
Privacy in BotFather and re-adding the bot, or granting admin status, can be
necessary for group visibility. Avoid granting extra rights unnecessarily.
The merged client retries reply update parsing without nested replies if the
initial cbgram parse fails or times out, then attempts to fetch a missing
same-chat command target. Search for `Reply update parsing failed` or
`Could not fetch replied message` in service logs; a dispatched command can
still lack its target when Telegram makes it unavailable. Cross-chat,
inaccessible, deleted and ephemeral reply targets may not be fetchable. See
https://core.telegram.org/bots/features and
https://core.telegram.org/bots/faq. For downloader delivery, confirm the MP4
has the expected caption, playback dimensions, duration and thumbnail; try a
silent and an audio-containing MP4. A generated thumbnail depends on a working
ffmpeg binary and a decodable frame.

The repository audit and CI do not send messages to Telegram. A staging operator
must perform and record this check; no live Telegram verification is claimed by
the unit-test results.
