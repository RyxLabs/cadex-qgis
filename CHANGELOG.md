# Changelog

What changed in CADex for its users, newest version first, in Romanian and then in English.
The entries of the newest version, under the same headings, are also the `changelog` of
`metadata.txt`, which the QGIS Plugin Manager shows, and the notes of its GitHub release.

A version still in progress is headed `## <version> - unreleased`; on release day,
`unreleased` is replaced with the date (YYYY-MM-DD).

## 0.4.0 - 2026-12-10

### Adăugat

- Conversie CGXML: panoul Imobile CGXML de lângă hartă listează imobilele și problemele
  conversiei, iar un clic le arată pe hartă.
- Conversie CGXML verifică și geometria: contururi invalide, suprapuneri și construcții ieșite
  din imobil.
- Conversie CGXML poate scrie construcțiile câte un layer pe destinație, fiecare în culoarea ei.

### Corectat

- DXF: o etichetă poate fi găsită în programele CAD după textul ei; spațiile erau scrise ca
  spații fixe.
- DXF: culorile layerelor, metrul ca unitate și vederea inițială nu mai depind de fișierul
  header.dxf al GDAL.
- Conversie CGXML: un rezultat care înlocuiește unul deschis în proiect îi ia locul în lista de
  layere, în grupul lui, în loc să lase un grup gol.

### Added

- Conversie CGXML: the Imobile CGXML panel beside the map lists the imobile and the problems of
  the conversion, and a click shows them on the map.
- Conversie CGXML also checks the geometry: invalid outlines, overlaps and construcții reaching
  out of their imobil.
- Conversie CGXML can write the construcții to one layer per destinație, each in its own colour.

### Fixed

- DXF: a label can be found by its text in CAD programs; its spaces were written as
  non-breaking spaces.
- DXF: the layer colours, the metre as the unit and the opening view no longer depend on GDAL's
  header.dxf file.
- Conversie CGXML: a result that replaces one open in the project takes its place in the layer
  list, in its group, instead of leaving an empty group.

## 0.3.0 - 2026-11-20

### Adăugat

- Topologie Construcții are o toleranță, 'Ieșire construcții' în fereastră și 'Cât poate ieși
  construcția din imobil' în Processing (implicit 1 cm): o construcție se taie când un punct al
  ei iese din imobil cu mai mult decât toleranța sau când o parte a ei mai lată decât toleranța
  stă în afara imobilului. Verificare Topologică raportează după aceeași regulă.
- Verificare Topologică raportează golurile închise între imobile din două sau mai multe
  sectoare, ca avertismente.
- Conversie CGXML avertizează când suprafața calculată din coordonate diferă cu mai mult de 1 mp
  de suprafața măsurată scrisă în fișier.
- Diminuare Suprafețe arată cu cât depășește conturul suma suprafețelor din acte, în fereastră,
  în raportul Excel și ca rezultatul SURPLUS din Processing.
- Comparator (layere) în Processing: când coloanele cheie sunt lăsate necompletate, se folosesc
  cheile pe care le-ar preselecta fereastra, iar cu 'Compară și coloanele' nebifat se compară
  doar geometria.

### Modificat

- Desenul DXF se scrie cu GDAL, care este inclus în QGIS, deci CADex nu mai are nevoie de niciun
  pachet Python suplimentar și nu mai instalează ezdxf. Etichetele sunt de tip MTEXT. Folderul
  cadex_libs creat de versiunea 0.2.0 în profilul QGIS nu mai este folosit și poate fi șters.
- Diminuare Suprafețe nu mai majorează suprafețele: când conturul este mai mare decât suma
  suprafețelor din acte, acestea rămân neschimbate, iar rotunjirea nu dă niciunei parcele mai
  mult decât suprafața ei din acte.
- Comparator: regulile pentru un export eTerra comparat cu o livrare se aplică atunci când exact
  una dintre cele două surse este export eTerra, oricum s-ar potrivi fișierele, iar rezultatul
  numește sursa recunoscută ca export. Două livrări potrivite după IE se compară ca două livrări.
- Punctele unui contur CGXML se unesc în ordinea identificatorului lor (POINTID).
- Căile de ieșire, căile surselor și coloanele alese manual se rețin pentru proiectul în care au
  fost folosite, iar întrebarea dinaintea înlocuirii unui fișier arată calea lui completă. Căile
  reținute de versiunea 0.2.0 pentru toate proiectele nu mai sunt propuse: alegeți-le din nou în
  proiectul care le folosește.
- Literele ş și ţ scrise cu sedilă sunt aceleași cu ș și ț în toate comparațiile.
- DXF: eticheta unui imobil se pune în partea lui neacoperită de construcții, iar etichetele
  construcțiilor au cel mult 1,5 m înălțime, astfel încât etichetele se suprapun rar.
- Coloanele text din Shapefile au 254 de octeți pentru adresă, persoane și observații, 80 pentru
  nume și numere și 20 pentru coduri, sau cât valoarea cea mai lungă când aceasta depășește
  lățimea, astfel încât fișierele au cam jumătate din dimensiunea din 0.2.0, iar fiecare coloană
  poate fi completată și ulterior.

### Corectat

- Verificare Topologică cu limitele sectoarelor raporta imobile ca ieșite din sector și sectoare
  întregi ca neacoperite atunci când colțul unui vecin se afla la o fracțiune de milimetru de o
  latură. Din același motiv, Raport Intravilan putea încadra ca extravilan un imobil aflat în
  interiorul conturului.
- După o verificare a fișierelor CGXML, Verificare Topologică păstra '(numărul elementului)' și
  '(un singur sector)' ca alegeri ale utilizatorului, iar verificările ulterioare ale layerelor
  pierdeau ID-urile imobilelor și regula pentru sectorul drumurilor.
- Verificare Topologică: limitele fără coloană de sector, limitele sectoarelor care nu se află
  printre imobilele verificate și golurile comune pentru două limite dădeau probleme false sau
  repetate. Verificarea cu limite este de câteva ori mai rapidă, iar Anulează are efect imediat.
- Verificare Topologică în Processing se oprește cu un mesaj, în loc să raporteze că nu există
  probleme, când niciun imobil din layerul sau din fișierele alese nu a putut fi verificat.
- Conversie CGXML: un contur cu primul punct scris de două ori pierdea acel colț; un număr prea
  lung pentru un câmp de 64 de biți oprea toată conversia; o sursă aleasă care nu există era
  omisă fără mesaj; parcelele, construcțiile și punctele numerotate pentru alt imobil decât
  singurul din fișier erau omise fără mesaj.
- Comparator: numerele întregi de zece cifre sau mai multe care diferă la ultimele cifre erau
  considerate egale; layerele de puncte și de linii nu arătau niciodată o geometrie mutată; doi
  proprietari cu același nume erau numărați ca unul; fereastra și Processing alegeau chei
  diferite pentru aceleași layere.
- Diminuare Suprafețe lăsa deoparte ca rând de total o parcelă cu cuvântul 'total' în numele
  proprietarului sau într-o observație; 'N/A', 'nu are', 'lipsă' și '?' erau considerate CF/IE;
  fereastra nu mai răspundea la tabele de o mie de rânduri sau mai mari.
- Raport Intravilan: cu toleranța 0, imobilele din interiorul conturului erau încadrate ca
  parțiale; un layer de contur cu două poligoane mari rula zeci de minute; un imobil aflat în
  întregime de o parte a limitei arăta 1 mp de cealaltă parte; totalurile din foaia Sumar
  adunau rânduri rotunjite.
- Rapoartele Excel cu caractere nepermise în XML nu puteau fi deschise, iar numerele întregi de
  douăsprezece cifre sau mai multe își pierdeau cifre. Tabelele cu date calendaristice, cu prima
  foaie ascunsă sau cu celule formatate departe de date și fișierele CSV cu un rând de titlu sau
  fără separatori la sfârșitul rândului erau citite greșit.
- O rulare care se termină după deschiderea altui proiect nu mai adaugă layerele ei în acel
  proiect.
- Un model care dă layerele din 'Conversie CGXML' altor algoritmi CADex le găsește coloanele de
  ID, de sector și de construcție.
- Ferestrele urmează schimbarea temei QGIS; focusul tastaturii se vede pe comutatorul dintre
  moduri; câmpurile de cale și butoanele cu pictogramă au nume pentru cititoarele de ecran;
  butoanele și etichetele au scurtături cu Alt.
- Conversie CGXML, Verificare Topologică și Comparatorul nu se mai blochează cât timp se listează
  un folder de pe o unitate lentă sau din rețea: listarea se face în fundal, iar rularea pornește
  după ce fișierele sunt găsite.
- Diminuare Suprafețe alegea pentru suprafețele din acte și pentru CF/IE o coloană reținută de la
  alt tabel, chiar și una pe care utilizatorul nu o alesese.
- Verificare Topologică și Topologie Construcții uitau '(după suprapunere)' ales pentru imobilul
  construcțiilor.
- Un fișier CGXML cu DOCTYPE este refuzat, iar un fișier dintr-o arhivă ZIP mai mare decât
  declară antetul arhivei nu mai este citit în memorie.

### Added

- Topologie Construcții has a tolerance, 'Ieșire construcții' in the window and 'Cât poate ieși
  construcția din imobil' in Processing (1 cm by default): a construcție is cut when one of its
  points lies more than the tolerance outside its imobil, or a part of it wider than the
  tolerance lies outside it. Verificare Topologică reports by the same rule.
- Verificare Topologică reports the gaps enclosed by imobile of two or more sectors, as warnings.
- Conversie CGXML warns when the area built from the coordinates differs by more than 1 mp from
  the measured area written in the file.
- Diminuare Suprafețe states the surplus when the contour is larger than the sum of the deed
  areas, in the window, in the Excel report and as the Processing output SURPLUS.
- Comparator (layere) in Processing: when the key columns are left empty, the keys the window
  would preselect are used, and with 'Compară și coloanele' off only the geometry is compared.

### Changed

- DXF is written with GDAL, which QGIS includes, so CADex needs no extra Python package and no
  longer installs ezdxf. Labels are MTEXT. The folder cadex_libs that version 0.2.0 created in
  the QGIS profile is not used any more and can be deleted.
- Diminuare Suprafețe never increases areas: with a contour larger than the sum of the deed areas
  they stay as they are, and rounding gives no parcel more than its deed area.
- Comparator: the rules for an eTerra export against a delivery apply when exactly one of the two
  sources is an eTerra export, whichever way the files are paired, and the result names the
  source taken as the export. Two deliveries paired by IE are compared as two deliveries.
- The points of a CGXML outline are joined in the order of their POINTID.
- Output paths, source paths and columns picked by hand are remembered for the project they were
  used in, and the question before replacing a file shows its full path. Paths that version 0.2.0
  remembered for every project are not offered again: pick each of them again in the project
  that uses it.
- The letters ş and ţ written with a cedilla are the same as ș and ț in every comparison.
- DXF: an imobil's label is placed where none of its construcții stand, and construcție labels
  are at most 1.5 m high, so labels seldom lie on top of each other.
- Shapefile text columns are 254 bytes wide for the address, persons and notes, 80 for names and
  numbers and 20 for codes, or as wide as a longer value, so the files are about half the size
  they were in 0.2.0 and every column can still be filled in later.

### Fixed

- Verificare Topologică with sector outlines reported imobile as lying outside their sector, and
  whole sectors as not covered, when a neighbour's corner lay a fraction of a millimetre beside
  an edge. Raport Intravilan could class an imobil inside the contour as extravilan for the same
  reason.
- After a check of CGXML files, Verificare Topologică kept '(numărul elementului)' and '(un
  singur sector)' as if the user had chosen them, so later checks of layers lost the IDs of the
  imobile and the rule for the roads sector.
- Verificare Topologică: outlines without a sector column, outlines of sectors that are not among
  the checked imobile and gaps shared by two outlines gave false or repeated findings. The check
  with outlines is several times faster and Cancel takes effect at once.
- Verificare Topologică in Processing stops with a message, instead of reporting no problem, when
  not one imobil of the chosen layer or files could be checked.
- Conversie CGXML: an outline whose first point is written twice lost that corner; a number too
  long for a 64-bit field stopped the whole conversion; a chosen source that does not exist was
  left out without a message; parcels, construcții and points numbered for another imobil than
  the only one in the file were dropped without a message.
- Comparator: whole numbers of ten digits and more that differ in their last digits counted as
  equal; point and line layers never showed a moved geometry; two owners with the same name
  counted as one; the window and Processing chose different keys for the same layers.
- Diminuare Suprafețe left a parcel out as a total row when its owner or a remark held the word
  'total'; 'N/A', 'nu are', 'lipsă' and '?' counted as a CF/IE; the window stopped responding on
  tables of a thousand rows and more.
- Raport Intravilan: with tolerance 0, imobile inside the contour were classed as partial; a
  contour layer of two large polygons ran for tens of minutes; an imobil wholly on one side
  showed 1 mp on the other; the totals of the Sumar sheet added up rounded rows.
- Excel reports holding characters that XML does not allow could not be opened, and whole numbers
  of twelve digits and more lost digits. Tables with dates, a hidden first sheet or formatted
  cells far from the data, and CSV files with a title line or without separators at the end of a
  line, were read wrongly.
- A run that ends after another project was opened no longer adds its layers to that project.
- A model that passes the layers of 'Conversie CGXML' to the other CADex algorithms finds their
  ID, sector and construcție columns.
- The windows follow a change of the QGIS theme; keyboard focus is visible on the switch between
  modes; path fields and icon buttons have names for screen readers; buttons and labels have Alt
  shortcuts.
- Conversie CGXML, Verificare Topologică and the Comparator no longer stop responding while a
  folder on a slow or network drive is listed: the listing runs in the background and the run
  starts once the files are found.
- Diminuare Suprafețe chose a column remembered from another table, even one the user had not
  picked, for the deed areas and for CF/IE.
- Verificare Topologică and Topologie Construcții forgot '(după suprapunere)' chosen for the
  imobil of the construcții.
- A CGXML file with a DOCTYPE is refused, and a ZIP member larger than its header declares is no
  longer read into memory.

## 0.2.0 - 2026-10-13

- Prima versiune publică: conversia CGXML, raportul intravilan / extravilan, diminuarea
  suprafețelor, comparatorul pentru layere și fișiere CGXML, verificarea topologică și
  topologia construcțiilor, fiecare disponibil și în Processing Toolbox.
- First public release: CGXML conversion, intravilan / extravilan report, area reduction,
  comparator for layers and CGXML files, topology check and building topology, each also
  available in the Processing Toolbox.
