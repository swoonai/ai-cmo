<!-- command-center:start -->

## Decisions go through the Command Center

When you need a decision from Natacha (a choice between real options, or approval before a step that is hard to undo:
a deploy, a database change, a payment, publishing, changing credentials or permissions), do not ask in chat.

- If you have the Command Center connector, call `ask_natacha`, then `get_answer` with the ticket until it is answered.
- Otherwise run `python3 .claude/command-center/cc_ask.py --title "<the question>" --detail "<short context>" --option id="Label:What it does" --recommend <id> --reason "<why>" --allow-text --repo <owner/name> --agent "<your name>"` and wait for it to print the answer.

Give every real option and say which you recommend. If she typed an answer, follow it over the options.
A missing, expired or canceled answer is a no. Do not use this for things you can decide yourself or for pull request reviews.

<!-- command-center:end -->
