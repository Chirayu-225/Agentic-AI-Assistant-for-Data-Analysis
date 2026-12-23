# Load test results

Measured in December 2026 on one computer: Windows 11, 16 processor threads, 16 GB of memory. The same computer ran the app, the database and the program that plays the people, and other programs were open. The AI and the embedding model were stand-ins, so the times say how long the app itself takes, not how long a real AI takes. How to run it is in the [README](../README.md#load-test).

## Results

Two backends and one worker. Each run started with an empty throwaway database.

| Run | Requests | A second | Question: half / 95% within | Everything else: half / 95% within | AI calls | Jobs | Memory: a backend / the worker | Wrong |
|---|---|---|---|---|---|---|---|---|
| 1 person, 3 min | 32 | 0.2 | 4.2 s / 5.0 s | 0.03 s / 0.14 s | 17 | 1 done | 634 MB / 578 MB | nothing |
| 5 people, 3 min | 174 | 1.0 | 4.3 s / 6.2 s | 0.02 s / 0.17 s | 94 | 5 done | 637 MB / 620 MB | nothing |
| 10 people, 3 min | 308 | 1.7 | 5.2 s / 6.6 s | 0.03 s / 0.16 s | 172 | 11 done | 641 MB / 618 MB | nothing |
| 20 people, 3 min | 695 | 3.9 | 6.0 s / 7.2 s | 0.03 s / 0.08 s | 339 | 24 done | 648 MB / 621 MB | nothing |
| 40 people, 3 min | 1,053 | 5.8 | 9.4 s / 12.0 s | 0.03 s / 0.11 s | 517 | 29 done | 664 MB / 621 MB | nothing |
| 10 people with many jobs, the worker is killed while it does one, 3 min | 683 | 3.8 | 4.8 s / 6.6 s | 0.02 s / 0.05 s | 176 | 46 done, 2 interrupted | 638 MB / 621 MB | nothing |
| 10 people, and one user who sends far too much, 3 min | 513 | 2.9 | 5.7 s / 7.8 s | 0.02 s / 0.14 s | 258 | 16 done | 652 MB / 620 MB | nothing |
| 10 people, the stand-in for the AI is slow, 1.5 min | 156 | 1.7 | 11.2 s / 15.3 s | 0.03 s / 0.17 s | 59 | 4 done | 642 MB / 618 MB | nothing |
| 10 people, one AI call in three fails, 1.5 min | 199 | 2.2 | 4.1 s / 6.6 s | 0.03 s / 0.19 s | 82 | 5 done, 2 failed | 641 MB / 620 MB | nothing |
| 10 people, one AI call in three is refused, 1.5 min | 228 | 2.5 | 0.8 s / 6.0 s | 0.03 s / 0.19 s | 48 | 7 done, 2 failed | 641 MB / 621 MB | nothing |
| 10 people, 40 AI calls a day for everybody, 1.5 min | 218 | 2.4 | 0.0 s / 6.1 s | 0.03 s / 0.16 s | 40 | 3 done, 2 failed | 641 MB / 619 MB | nothing |
| 20 people, three times as long, 9 min | 1,795 | 3.3 | 6.2 s / 7.4 s | 0.03 s / 0.06 s | 976 | 61 done | 654 MB / 622 MB | nothing |

- **A question** includes the 0.5 to 3 seconds that the stand-in for the AI waits, and starting the protected process that does the calculation.
- **Everything else** is opening lists and saved answers, uploading small files, starting long work and asking how far it is.
- **Jobs** are documents and Auto-Analyze reports. When the worker was killed, the two jobs it was doing were marked as interrupted, and no AI call was repeated. In the runs with a failing AI, and in the one with the daily limit, the failed jobs said so.
- **Wrong** counts broken rules: a person sees a word that belongs to somebody else, a request without an answer, a job that is lost or done twice, a counter that is not exact, a limit that is passed, a try to reach the internet, and in the longest run memory that keeps growing.

## Targets

They were set after measuring, with some room, for this computer and 20 people at once:

| What | Target | Measured |
|---|---|---|
| A question, 95 of 100 | 10 s, with the stand-in for the AI | 7.4 s in 9 minutes, 7.2 s in 3 |
| Everything else, 95 of 100 | 0.5 s | 0.08 s |
| Broken rules | none | none |
| Memory of a backend after 9 minutes | does not keep growing | it does not |

With 40 people a question took up to 12 seconds. That is over the target. The computer is then busy with the calculations, of which each needs a process of its own.

## What the load test found

- **A wrong message at the start of a day.** When two processes made the first AI call of a day at the same moment, one person could be told that the calls of all users were used up. No limit was passed. Corrected.
- **A request without an answer.** A connection was closed after five quiet seconds, sometimes just when the next request was sent. With 40 people it happened twice in three minutes. It now stays open for 75 seconds. Corrected, and the run was repeated without a lost request.
- **Three mistakes in the load test itself.** Its first rule for failed AI calls was wrong. It counted jobs that had stopped at the daily limit as a fault. And two threads could write over each other in its own list of AI calls. The runs concerned were repeated.

## Limits of these numbers

- A real AI answers more slowly and has limits of its own. The free tier allows far fewer questions a minute than 40 people ask.
- The files were small, up to 300 rows. Large files need more time and memory.
- The longest run was 9 minutes. Nothing is known about days.
