# Manual test session

One short session, about 30 minutes, with real sign-in and real model answers. The automated tests use stand-ins for Google, GitHub and the models, so only this session tries the real ones.

**Use throwaway files and two accounts whose data you do not mind deleting.** The last part deletes an account. Set the app up first as described in the README, "Getting started".

You need:
- account A: a Google account, and a GitHub account with the same verified email;
- account B: another account, in a second browser or a private window;
- two small made-up spreadsheets that share an ID column, and two short made-up PDFs, one with a table.

## Sign-in and two accounts

| Do | Expect |
|---|---|
| Open `http://localhost:3000` and sign in with Google (A) | You reach the app; your email is in the account menu |
| Sign out, then sign in with GitHub using the same email | The same account, with the same data later on |
| Sign out, press a provider button and cancel there | The sign-in page says so in a plain sentence; you are not signed in |
| In the second browser sign in as B | An empty My datasets and History |

## Real model answers (A)

| Do | Expect |
|---|---|
| Upload both spreadsheets; ask "total" and "average by" questions about one | Numbers that match a count you make yourself; each answer says how it was computed |
| Run Auto-Analyze and ask one follow-up | The page counts the AI calls while it runs; then findings and charts, and a follow-up answer |
| Run Auto-Analyze on the other spreadsheet, close the page at once, and open the file from My datasets a minute later | The report is there, with the time it finished |
| Run the Data Quality Agent and press Cancel | It says that it was cancelled and that your data was not changed |
| Ask one question across both files on Join Datasets | A result marked BETA |
| Upload one PDF, close the page at once, and open the PDF from My datasets a little later | It was indexed meanwhile, or shows how far it is |
| Upload both PDFs and ask two questions | Answers with passage numbers, marked BETA; the figure check names what it found |
| In B's browser, paste the address of one of A's saved answers | "This saved answer is not available" |

## Restart and history (A)

| Do | Expect |
|---|---|
| Stop both servers and start them again | Still signed in |
| Open a dataset and a document from My datasets | Both open without uploading or indexing again |
| Open saved answers in History | Shown as before, with the date saved; no new AI call on the Account page's counter |
| Clean one spreadsheet, then open an older answer about it | It says the data has changed and offers to ask again |

## Limits (A)

```powershell
.\astfs\Scripts\python.exe -m auth.set_limit <email of A> 2
```

Ask new questions until you read "You have used today's 2 AI calls". B can still ask. Then put it back:

```powershell
.\astfs\Scripts\python.exe -m auth.set_limit <email of A> default
```

## Delete

| Do | Expect |
|---|---|
| Delete one dataset | The confirmation lists what goes and what stays; only that goes |
| Delete one PDF | Its tables and saved answers go; the other PDF still answers |
| Delete one saved answer | It is gone from History |
| On Account, *Delete my data*, type `DELETE` | You land on the sign-in page with a message that the account is deleted |
| Sign in again as A | An empty account |
| Look at B | Everything of B is still there |

## Audit chain

```powershell
.\astfs\Scripts\python.exe -m audit.verify
```

Expect "The audit chain is intact".
