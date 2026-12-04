# Ugly Sweater Contest

A small party game for the ugly sweater contest at a Christmas party. Guests take a photo of their sweater, give it a title and add it; guests without a sweater just vote. Everyone gets 100 coins to give to their favorite sweaters. At midnight the stage on the TV reveals the winners with a drumroll.

It runs as one small Python server on [Railway](https://railway.com). Guests only need their phone: no app, no account. A phone stays the same guest (same sweater, same coins) because it remembers its guest card.

![The stage on the TV: countdown during the party, the winner at the end](docs/stage.jpg)

![On the phones: join, vote, results](docs/phones.jpg)

## Pages

| Address | What it is for |
| --- | --- |
| `/` | The page guests open on their phones. The QR codes on the stage and on the sign lead here. |
| `/buehne` | The stage: put it on the TV or a projector. Countdown, live numbers, QR code and, at the end, the winner reveal. |
| `/admin` | Voting end time, closing the voting, test mode, removing sweaters or guests, all results. Needs the admin PIN. |
| `/schild` | A printable A4 sign with the QR code (and optionally the Wi-Fi). |

## Deploy on Railway

1. Create a new project from this GitHub repo. Railway reads `railway.json` and starts `python src/server.py`.
2. Add a **volume** to the service and mount it at `/data`. Guests, votes and photos are kept there, so a redeploy loses nothing.
3. Set the variables of the service:
   - `DATA_DIR` = `/data`
   - `ADMIN_PIN` = your PIN, for example 4 digits
   - optional: `CONTEST_TZ` (default `Europe/Berlin`), used for the default voting end at midnight
4. Under Settings → Networking add your custom domain, e.g. `contest.example.com`, and create the CNAME record Railway shows at your DNS provider. The QR codes automatically use the address the pages are opened on.

Without `ADMIN_PIN` the server makes up a 4-digit PIN and prints it in the deploy log.

## Run it locally

```bash
python3 src/server.py
```

Then open http://localhost:8000 (guests), http://localhost:8000/buehne and http://localhost:8000/admin. Data goes into `contest_data/` next to `src/`.

## Testing with one phone: test mode

Turn on **Test mode** on the admin page. The guest page then shows a bar on top where you can add a new guest or switch back to a guest you played before. That way one phone can add several sweaters, vote for the others' sweaters and see each guest's result. Before the party, turn test mode off and use **Reset everything** on the admin page to delete the test guests, photos and votes.

## How the evening works

1. **Join.** At the entrance guests scan the QR code and enter their first name. They get 100 coins.
2. **Add the sweater.** Take a photo, give it a title. Sweaters only show the photo and the title; nobody sees who brought what. Guests without a sweater can still vote.
3. **Vote.** Guests give their coins to the sweaters they like, 10 at a time, and can move them around until voting ends. You can't vote for your own sweater.
4. **Results.** Voting closes by itself at the set time (default: the next midnight) or earlier with "Close voting" on the stage. Then press "Show results" (or Space) on the stage: 3rd place, 2nd place, drumroll, winner. Only the winners' names are revealed, and everyone sees their own placement on their phone.

A guest is remembered by their browser, also after closing the tab. There is no login: in another browser, a private tab or after clearing the browser data they would be a new guest.

## Settings

Most things can be changed on the Admin page while the contest is running: when voting ends, how many winners the stage shows, the Wi-Fi name and password for the sign and the stage (optional), and the guest link (empty = automatic).

Coins per guest (100), coins per tap (10) and the name of the coins are at the top of `src/server.py`.

## Code

`src/server.py` is a Python server that only uses the standard library; the pages are plain HTML, CSS and JavaScript in `src/` and are served as they are. Some code comments and names are in German.
