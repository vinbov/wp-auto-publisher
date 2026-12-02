# WordPress Auto Publisher (`wp-auto-publisher`)

Tool automatico per **ricercare argomenti correlati**, **scrivere articoli completi in HTML**, **allegare un'immagine pertinente** e **pubblicare su WordPress almeno 3 volte a settimana** nel cloud — **senza API key esterne e senza abbonamenti**.

---

## Zero API Key e Zero Abbonamenti

- **Scrittura & Analisi AI**: usa **GitHub Models** integrato gratuitamente dentro GitHub Actions tramite il token automatico `GITHUB_TOKEN` (nessun account OpenAI/Gemini da creare, nessuna carta di credito).
- **Ricerca notizie e contesto**: usa gli articoli già presenti sul tuo sito WordPress + **Google News RSS** + **Wikipedia API** + eventuali tuoi feed RSS (tutti gratuiti e senza API key).
- **Immagini**: usa **Openverse** e **Wikimedia Commons** in automatico con licenze libere (zero API key, nessuna immagine ripetuta).
- **Pubblicazione su WordPress**: usa la funzione gratuita già inclusa dentro WordPress (*Password applicazioni*, senza plugin a pagamento).

---

## Come si configura in 5 minuti

### 1. Crea la Password Applicazione sul tuo WordPress
*(Serve solo per permettere allo script di pubblicare sul tuo sito invece di fare il login manuale)*
1. Entra nella bacheca WordPress del tuo sito.
2. Vai su **Utenti → Profilo**.
3. Scorri fino a **Password applicazioni** (*Application Passwords*).
4. Scrivi un nome (es. `Auto Publisher`) e clicca **Aggiungi nuova password applicazione**.
5. Copia la password generata (es. `abcd 1234 efgh 5678 ...`).

### 2. Personalizza `config.yaml`
Apri `config.yaml` e inserisci:
- `site.name`, `site.niche_description`, `site.tone`, `site.target_audience`
- `topics.pillars` (i temi principali del tuo sito)
- `topics.news_keywords` e/o eventuali `topics.rss_feeds`

### 3. Carica su GitHub (account gratuito)
1. Crea un repository **privato** gratuito su GitHub e carica questa cartella.
2. Vai su **Settings → Secrets and variables → Actions → New repository secret** e aggiungi **solo** i 3 dati del tuo sito WordPress:
   - `WP_URL` → es. `https://tuosito.it` (senza `/` finale)
   - `WP_USERNAME` → il tuo username WordPress
   - `WP_APP_PASSWORD` → la password applicazione del punto 1
3. Vai nella scheda **Actions** del repository:
   - Seleziona **Auto Publish WordPress Articles → Run workflow**.
   - Fai un primo test con `dry_run: true` per scaricare l'anteprima (HTML + immagine) senza pubblicare.
4. Da quel momento pubblicherà in automatico **ogni Lunedì, Mercoledì e Venerdì alle 08:00 UTC** (09:00/10:00 in Italia) senza che tu faccia nulla.

---

## Cambiare frequenza (3, 4 o 7 articoli a settimana)

Nel file `.github/workflows/auto-publish.yml`, modifica la riga:
```yaml
- cron: '0 8 * * 1,3,5'
```
- `1,3,5` = Lunedì, Mercoledì, Venerdì (**3 articoli/settimana**)
- `1,2,4,6` = 4 articoli/settimana
- `0 8 * * *` = ogni giorno (**7 articoli/settimana**)
