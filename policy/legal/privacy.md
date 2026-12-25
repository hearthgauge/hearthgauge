# Privacy

Your build file is computed on our server and not stored. There is no account, no ad and no third-party tracker.

Last updated: {{UPDATED}}

## What we receive, and for how long

- **Your build.** The file you open, or the character you make, goes to our server ({{HOST_API}}) each time a figure is computed. The file is kept {{BUILD_BYTES}}. What was read from your last builds stays in memory until other builds replace it, so that the next change is faster. Files can be up to {{UPLOAD_CAP_MB}} MB.
- **The first report of a build.** The computed report, which can include the build or character name, is kept {{CACHE_DAYS}} days.
- **What you share.** A shared report or a short link is stored when you ask for one, with the character name if there is one, until {{SHARE_DAYS}} days after someone last opened it. Anyone with the link can read it. Your delete code removes it; copies at Cloudflare last up to {{EDGE_CACHE_MINUTES}} minutes more, and a note that the link was removed stays {{TOMBSTONE_DAYS}} days.
- **Answers and reports on the Improve page.** We store what you type, and what the form lists under "Sent with it": the style, role and level of the build and the engine version. If your answer changes a number, the name you gave is shown there; your note never is. Your delete code erases it. An answer you replace is erased within 14 days. A scrambled form of your address, used to count one voice per connection, is erased after 90 days.
- **Technical records.** Our logs keep the time, page, result and size of each request for {{LOG_DAYS}} days, without your address, file or names. To limit abuse and count visitors, a scrambled form of your address is held in memory for the day. Do Not Track is respected.
- **Backups.** Shared items and answers are backed up for {{BACKUP_DAYS}} days, so a deleted one is gone from there within {{BACKUP_DAYS}} days.
<!--if:no_model_training_confirmed-->
- **AI.** Your file is not used to train any model, and no AI service receives it.
<!--endif-->

## What stays in your browser

<!--if:cookies_verified-->
- We set no cookies.
<!--else-->
- We set no tracking cookies.
<!--endif-->
- For this tab only (session storage): the build you opened, your changes and the versions you kept.
- Until you erase it: your theme, your delete codes, the builds you keep on My builds, and your lists on the Tools page. Both pages have a button to erase them.

## Who else is involved

- Cloudflare delivers the site and protects it. It sees your address, and runs a short check in your browser before your first build, and before you send an answer or a report.
- Oracle hosts the server that does the calculations and keeps what is listed above.
- Discord, if you write to us there. We delete the conversation on request.

Some of these are US companies. We do not sell your data.

## Your rights

{{PUBLISHER}} is responsible for this data. We use it to give you the service you ask for, and to keep it safe: this is our legitimate interest under the GDPR. You can ask to see it, correct it, erase it or object to its use: send a direct message to {{TAKEDOWN_CONTACT}} starting with "Privacy". We hold no account for you, so add the share link if there is one. You can also complain to your data protection authority (in France, the CNIL).
