# Ukens bridgeresultater – Aust-Agder

`oppdater.py` lager `site/index.html` med de tre beste i siste turnering for hver klubb i NBF Aust-Agder.
På GitHub kjøres scriptet automatisk hver natt, og siden publiseres med GitHub Pages.

## Oppsett på GitHub (én gang, ca. 10 minutter)
1. Lag en gratis konto på github.com hvis du ikke har en.
2. Trykk **+ → New repository**. Gi repoet et navn, f.eks. `ukens-bridge`, og velg **Public**.
   GitHub Pages er bare gratis for offentlige repoer, og repoet inneholder ingen hemmeligheter.
3. I det nye repoet trykker du **uploading an existing file**. Dra inn disse filene og mappene fra
   `C:\Users\tobi\bridgeresultater`:
   - `oppdater.py`
   - `README.md`
   - `.gitignore`
   - mappen `.github`, som inneholder `workflows/oppdater.yml`

   Trykk **Commit changes**.
   > `.github` og `.gitignore` er skjult i Utforsker. Velg **Vis → Vis → Skjulte elementer** for å se dem.
   > Hvis mappen `.github` ikke blir med når du drar den inn, kan du opprette filen manuelt:
   > **Add file → Create new file**, skriv navnet `.github/workflows/oppdater.yml` og lim inn innholdet.
4. Gå til **Settings → Pages**. Under **Build and deployment → Source** velger du **GitHub Actions**.
5. Gå til **Actions → Oppdater bridgeresultater → Run workflow** for å kjøre første gang.
6. Når kjøringen er grønn, ligger siden på `https://<brukernavn>.github.io/ukens-bridge/`.
   Du finner også lenken under Settings → Pages.

Etter dette oppdateres siden hver natt (kl. 23.17, og en reservekjøring ca. kl. 04.43 – GitHub kan forsinke planlagte jobber), og datoen øverst viser når den sist ble oppdatert.
**Run workflow**-knappen oppdaterer siden med en gang, for eksempel når simultanresultatene er komplette.

## Kjøre lokalt
Dobbeltklikk `oppdater.bat`, eller kjør `python oppdater.py`. Resultatet havner i `site/index.html`.

## Hva scriptet gjør
- Klubblisten hentes fra nedtrekkslisten på nbfaustagder.org (reserveliste ligger i scriptet).
- For hver klubb leses resultatlisten på `bridge.no/<klubbnr>/resultater`, og den siste turneringen hentes.
- Klubber uten turnering de siste 14 dagene utelates (de nevnes nederst på siden).
- Score vises i prosent. Turneringer uten prosent, f.eks. IMP, viser poeng.
- Hvis det finnes en simultan på bridge.no samme dato (`bridge.no/var/ruter/html/9901/<dato>.htm`),
  vises plasseringen til topp 3 i simultanen. Det lages også en egen boks med de beste Aust-Agder-parene i simultanen.
- Nettklubben BK Missklikk (klubb 0208) sjekkes for siste 7 dager. Par med en spiller fra kretsen vises hvis de vant
  (scratch eller handikap), og på 2.–3. plass hvis spillerne fra kretsen har under 150 mesterpoeng (`SVAK_MP`).
  Kriteriet står ikke på siden, og boksen utelates når ingen kvalifiserer.
- Største handikapforbedring i kretsen vises øverst. Handikap oppdateres ca. 40 timer etter turneringen, så
  perioden er 7 dager som slutter 2 dager før kjøringen (`HCP_FORSINKELSE`, `HCP_DAGER`). Tallene leses fra
  handikapfanen på spillerprofilene på bridge.no (ca. 235 profiler, tar et halvt minutt).
- «Ukens uflaks» oppe til høyre viser den som har gått mest opp i handikap i samme periode,
  bare blant spillere med minst 150 mesterpoeng (`UFLAKS_MIN_MP`).
  Mesterpoeng og medlemsnummer hentes fra kretsens medlemsliste på bridge.no (`kretsid=10`).

## Innstillinger
Øverst i `oppdater.py`: `MAX_ALDER_DAGER`, `ANTALL_TOPP`, `ANTALL_KRETS_I_SIMULTAN`, `MISSKLIKK_DAGER`, `SVAK_MP`.
Tidspunktet for nattkjøringen endres i `.github/workflows/oppdater.yml` (`cron`, i UTC).

## Hvis noe feiler
- Under **Actions** ser du loggen for hver kjøring. Feiler en kjøring, sender GitHub deg en e-post.
- GitHub slår av nattlige kjøringer i offentlige repoer etter 60 dager uten endringer i repoet.
  Da får du en e-post, og du slår dem på igjen med **Enable workflow** under Actions.
