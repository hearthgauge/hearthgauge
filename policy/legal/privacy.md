# Privacy

Last updated: {{UPDATED}}

## Who is responsible

{{NAME}} is run by {{PUBLISHER}}. Questions and requests about your data: send a direct message to {{TAKEDOWN_CONTACT}}, starting with "Privacy".

## What happens when you upload a build

- Your .DDOBuild file is sent over HTTPS, through Cloudflare, to our server ({{HOST_API}}). It must be at most {{UPLOAD_CAP_MB}} MB.
- The file is kept {{BUILD_BYTES}}. It is never written to a log, and it is used for nothing but computing your report.
- The server then keeps the computed report (not your file) for {{CACHE_DAYS}} days, filed under a hash of the file so the same file is not computed twice. The report holds game numbers and may include the build or character name written in your file.
- A short-lived result handle, valid {{HANDLE_HOURS}} hours, lets your browser fetch the report.
<!--if:no_model_training_confirmed-->
- Your file is not used to train any model, and no AI service receives it.
<!--endif-->

## Shared links

A link is created only when you click Share. It stores the report (which may include the build or character name) until {{SHARE_DAYS}} days after the last time anyone opened it. Anyone who has the link can read it; search engines are told not to index it. You receive a delete code: with it you can delete the share at any time. Your browser keeps the link and the delete code in its local storage so you can find them again.

After a deletion, a small record (share id, removal time, reason) is kept {{TOMBSTONE_DAYS}} days so the link answers "gone" instead of "unknown". Shared links are cached by Cloudflare for {{EDGE_CACHE_SECONDS}} seconds, so a deleted share can remain readable for up to that long. Other sites that already made a link preview keep their copy; we cannot recall it.

## Answers and reports on the Improve page

When you answer a question or report a number, we store what you typed: the answer, how you know, the optional numbers about your character, and the optional name and note. A report or an answer sent from a result page also carries what that result says about the build, as shown under "Sent with it": its style, role, level and the engine version; the build file and the character name are not sent. We store no address. A keyed hash of it (of its /64 prefix for IPv6) goes with your answer, so that one connection counts once per question; the hash is erased after 90 days. If your answer changes a number, the name you gave is shown on the Improve page. The note is never shown. You receive a delete code, kept by your browser: with it you can take the answer back, and it is then erased. If you answer the same question again, the first answer loses its name, note and hash at once and is erased within 14 days.

## Technical data and logs

- Cloudflare and our host process your IP address to deliver and protect the site. We keep no IP address on disk.
- To limit abuse, the server computes a salted hash of your address (and a network prefix for IPv6). The salt changes every day and the hash lives in memory only.
- Before your first upload, and before you send an answer or a report, a Cloudflare check (Turnstile) runs in your browser and receives browser signals. It gives your browser a signed pass valid {{PASS_MINUTES}} minutes.
- Server logs keep a request id, route, status, duration, size, error code and release id for {{LOG_DAYS}} days. They hold no file content, no file or character name and no IP address. Server administration (SSH) logs record the addresses of administrators for the same period.
- Cloudflare keeps its own records under its own policy.

## Counters, cookies and storage

- We count anonymous daily visitors: one number per day, computed from a salted hash of a network prefix of your address and your browser's User-Agent string. The salt changes every day and the hash is held in memory for the UTC day only. Do Not Track and Global Privacy Control are honoured. Nothing else measures you, and there is no third-party analytics.
<!--if:cookies_verified-->
- We set no cookies.
<!--else-->
- We set no tracking cookies. We have not yet checked whether the Cloudflare check sets any.
<!--endif-->
- Your browser's storage holds: {{LOCAL_STORAGE}}. These stay in your browser. The result you are looking at is kept in session storage, so that a reload of the page shows it again: it is for this tab only and is gone when you close the tab.

## Backups

A nightly backup holds shared reports, player answers, removal records and daily counters only. Uploads that were never shared are never backed up. Backups are kept {{BACKUP_DAYS}} days, so a deleted share or answer leaves the backups within {{BACKUP_DAYS}} days.

## Who else sees data

Cloudflare (DNS, TLS, static hosting, anti-abuse check), our server host and Discord if you send a request there: a Discord message shows your account name to the maintainer, and Discord's own privacy policy applies to it. The message itself stays in the maintainer's Discord conversation, with your account name, until the maintainer deletes it after the request is handled, and Discord keeps its own copies under its policy. Beyond that we keep only a three-line note without personal data. Some of these are US companies.

## Your rights

You can ask for access, erasure or objection by sending a direct message to {{TAKEDOWN_CONTACT}}; you can ask in the same message for the message itself to be deleted from the conversation. We hold no account or identifier for you, so to find a share we need its link. You can also complain to your local data protection authority.

## Children

This site is not aimed at children under 15.

## Changes

Changes are listed in the project's public history, and the date above is updated.
