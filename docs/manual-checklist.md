# Manual test session

One session of about 60 minutes, with real sign-in and real model answers. The automated tests use stand-ins for Google, GitHub and the models, so only this session tries the real ones.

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

## Teams (A and B)

| Do | Expect |
|---|---|
| As A: the button *Personal* in the header, new team "Test". Open its page **Team** and invite the address of B as viewer | The invitation is listed with its last day. No email is sent |
| Sign in as B in another browser | A notice with the name of the team and who invites. After *Join* the team can be chosen in the header |
| As A in the team: upload a made-up file and ask a question. As B: open My datasets and History of the team | B sees both, with the address of A as the one who added them, and cannot ask or upload |
| As A: make B an editor. As B: upload a file and delete it again | Both work. B cannot delete the file of A |
| As A: ask something about a file of B. As B: try to delete that file | Refused, because a colleague has worked with it. A can delete it |
| As A: delete the team by typing its name | It is gone for both; the personal files of both are still there |

## Private data (A)

Use a small made-up spreadsheet with the columns `region`, `project`, `email`, `amount`, at least ten rows, an email address in each. The names and addresses must be invented.

| Do | Expect |
|---|---|
| Upload it and look under the personal-data report | A line "Goes to the AI with a question: ..." that says it goes without the values of email. *Show exactly what is sent* has no email address in it |
| Read the notice about the report | It says that the file holds a lot of personal data and that nothing was sent yet |
| Ask a question | No answer; it says to press *Allow the AI for this file* first. The counter on the Account page has not moved |
| Press that button and ask again | An answer |
| Under *Show exactly what is sent* press *Mark as private* next to `project` | The line now also says without the values of project, and they are gone from the text |
| Ask for the total of one project by its name | The right number, although the name was masked for the AI. Check it by hand |
| Account menu, **Privacy**: choose *Strict* and save. Ask for the total amount by region | It still answers; compare the numbers. *Show exactly what is sent* has no value from a cell |
| Run Auto-Analyze, and ask a question about a PDF | Both say that the level is Strict |
| Choose *No AI* and save. Ask a question | It says that nothing is sent. The profile, rule-based cleaning and History still work |
| Go back to *Standard*, open **My activity** and search for "Sent to the AI" | One entry for each text that was sent, with its kinds and the provider, and none from the time of *No AI* |
| In a team where B is a viewer, open **Privacy** as B | B sees the settings and cannot change them |

What this cannot show: whether real models answer as well at *Strict*. Try your usual questions at both levels and note where the answers get worse.

## Metrics, monitoring and briefs (A and B)

Make two small files with the columns `day`, `region` and `amount`. *Week 1* holds about ten weeks up to last Sunday but one. *Week 2* is the same with one more week, in which one region is much lower. In a team of A (owner), add B as viewer.

| Do | Expect |
|---|---|
| As A: upload *Week 1*, open **Metrics**, make it a regular table called Orders | It asks until which day the data is complete |
| *Define a metric*: sum of `amount`, unit ₹, split by `region`, called Net revenue | A preview first; after saving, a chart by week. Check one week with a calculator |
| Describe a metric in your own words | The form is filled in; nothing is saved before you save it |
| On **Monitor**, watch Net revenue by week with a target and a rule for each kind: limit, change, unusual | The value beside its target |
| Upload *Week 2* as newer data of Orders | Within a minute there is an alert for the last week, with a correct sentence. No AI call was used |
| Upload a file without `region` as newer data | It is held, with the reason. The figures stay as they were |
| On **Privacy**, mark `region` of *Week 2* as private, look at the page of the metric, then take the mark off | The groups are not shown while it is marked, with the reason |
| On the page of the metric, look at **Why did it change** and the forecast | Your region is first. A forecast with a range, or a reason why there is none |
| Under **Investigate** ask *Why did net revenue fall last week?* | The steps appear with what each found, and the answer is in the History |
| Ask the same about *last quarter* | It says that it knows days, weeks and months only |
| On **Dashboards**, pin the metric and one saved answer | Both are shown again after a reload |
| On **Weekly brief**, make the brief for last week and *Let the AI write a summary* | Every figure is right. Note whether the sentences read well |
| Open the draft in two tabs. Change the text in one, approve in the other | The second refuses, because the text was changed |
| Approve it, and look at it as B | B sees the approved brief, not the drafts, and has no buttons to change anything |
| On **Memory**, add the word *turnover* for Net revenue and a rule that leaves out one region. Ask *What was the turnover?* | The answer says which word and which rule were used and how many rows were left out. *Without rules* gives the other figure |
| Set **Privacy** to *No AI*, then make another brief and investigation | Both work with text made by the app |
| As A, switch on the weekly schedule for a time a few minutes from now | The draft appears by itself while the worker runs |
| Optional: share a small Google Sheet with *anyone with the link* and add it as daily sheet | It is read at the time you chose. Take the sharing away: the page says that it could not be read |

Also look up the requests per day of both models on the limits page of your Groq account, and set `LLM_MODEL_DAILY_LIMIT` a little under it.

## Service page (A as administrator)

```powershell
.\astfs\Scripts\python.exe -m auth.make_admin a@example.com
```

Use the address A signs in with.

| Do | Expect |
|---|---|
| As A: account menu, **Service** | Backends and workers running, the AI calls of today, "intact" for the audit chain, and the list of people. No file name, question or team name |
| As B: open the address `/service` | B does not get the page |
| As A: *Change limit* of B to 1. As B: ask two new questions | The second is refused with the real number in the sentence. A question can need more than one call, so the first may be refused too |
| As A: leave the limit empty and save, then *Pause* B. As B: do anything | B is told that the account is paused, and cannot sign in again |
| As A: *Resume* B. As B: sign in | Everything of B is still there |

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
