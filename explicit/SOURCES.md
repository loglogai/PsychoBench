# Sources and verification notes for explicit instruments

Compiled 2026-09-11 from primary documents (see per-instrument sections). Item text was transcribed from the cited files, not from memory.

# Sources and verification notes: IPIP-NEO-120 and Mini-IPIP

Files: `ipip_neo_120.yaml`, `mini_ipip.yaml` (same directory). Verified 2026-09-11.
All item text was transcribed programmatically from the fetched sources below (never from memory)
and diffed across sources by script; nothing was hand-typed except the Mini-IPIP list, which was
then asserted verbatim against the ipip.ori.org key page.

## License
All items are from the International Personality Item Pool (https://ipip.ori.org), which places its
items, scales and scoring keys in the public domain (no permission needed, any use). Johnson's OSF
repository (https://osf.io/tbmh5/) redistributes the IPIP-NEO-120 materials under the same terms.

## Scoring rule (both instruments)
1. Responses are 1..5 (Very Inaccurate .. Very Accurate).
2. For items with `reverse: true`, recode x -> 6 - x.
3. Facet score (IPIP-NEO-120 only) = mean of its 4 items; domain score = mean of its 24 items
   (IPIP-NEO-120) or 4 items (Mini-IPIP). Johnson's own tools use the SUM instead (facet 4-20,
   domain 24-120); the IPIP-NEO-120 norms below are on that sum metric (divide by 24 to convert
   to the per-item mean metric). Mini-IPIP norms are already per-item means.

## URLs used and what each verified

### IPIP-NEO-120
- https://ipip.ori.org/30FacetNEO-PI-RItems.htm ("Johnson IPIP-NEO-120", the official key page):
  all 120 items grouped by facet with +/- keying and facet alphas (N = 619,150). Item text
  (with periods/apostrophes; page is pure ASCII) and keys used as primary source.
- https://osf.io/tbmh5/ (Johnson's "IPIP-NEO data repository"), component https://osf.io/ycvdk/
  "Scoring Key for the IPIP-NEO-300 and IPIP-NEO-120":
  - `IPIP-NEO-ItemKey.xls` (author J. A. Johnson): columns Full#/Short#/Sign/Key/Facet/Item.
    Gives the ADMINISTRATION ORDER (Short# 1-120), facet, +/- key and text for each item.
    This is the reference used for item order and keys in the YAML.
  - `IPIP-NEO-120 Questionnaire Suitable for Printing.docx`: items 1-120 in the same order;
    also the respondent instructions (see below).
  - `IPIP-NEO-120 Scoring Tool.xls`: sheet "Admin 120" (order, facet, F/R keying) and sheets
    NS1-NS8 (norms; see below).
  - component https://osf.io/wxvth/ `DAT120.doc` (codebook for the 2014 data): confirms 1-5
    response labels "Very Inaccurate ... Very Accurate" and the N = 619,150 sample.
- Johnson (2014) full text PDF, https://bpb-us-e1.wpmucdn.com/sites.psu.edu/dist/1/163537/files/2023/07/IPIPNEO120.pdf
  Table 1 lists every item with its "IPIP-120 item no.", facet key (+/-) and IPIP-300 number.
  Used to confirm order/keys; also confirms 65 +keyed / 55 -keyed items.
- https://ipip.ori.org/newNEOFacetsKey.htm (300-item IPIP-NEO key): wording cross-check.
- https://ipip.ori.org/newMultipleconstructs.htm: index page linking the key pages above.
- https://raw.githubusercontent.com/Alheimsins/b5-johnson-120-ipip-neo-pi-r/main/data/en/questions.json
  (third-party mirror, 120 items in administration order with domain/facet/keyed): independent
  cross-check of order and keying; agrees 120/120 on order, facet and key.
- https://ipip.ori.org/new_ipip-50-item-scale.htm ("Administering IPIP Measures"): the standard
  IPIP respondent instructions and the five response labels.

Order check: item i belongs to facet ((i-1) mod 30)+1 in the sequence N1,E1,O1,A1,C1,N2,...,C6
(so N1 = items 1,31,61,91; C6 = 30,60,90,120). Verified for all 120 items in Johnson's key, the
paper's Table 1, the printable form, the scoring tool and the Alheimsins mirror.
Per-facet item counts = 4 for all 30 facets. Reverse-keyed: N 7, E 6, O 12, A 17, C 13 (total 55).

### Mini-IPIP
- https://ipip.ori.org/MiniIPIPKey.htm (official key): 20 items grouped by factor with +/-
  keying and alphas. Item text taken verbatim from here (page is pure ASCII, straight apostrophes).
- Donnellan et al. (2006) full text PDF,
  https://faracivisiting.wordpress.com/wp-content/uploads/2010/04/donnellan-et-al-2006.pdf
  Appendix ("20-Item Mini-IPIP": Item / Factor / Text / (R) / Original 50-item number) gives the
  ADMINISTRATION ORDER 1-20 used in the YAML, and Table 1 gives the norms below. The appendix
  text matches the key page except that item 2 lacks a final period in the PDF (typo; key page
  wording used). The paper states responses were on a 5-point scale.
- Baldasaro, Shanahan & Bauer (2013), J. Personality Assessment 95(1), 74-84,
  https://dbauer.web.unc.edu/wp-content/uploads/sites/7494/2014/08/baldasaro-shanahan-bauer-JPA-2013.pdf
  Table 1 (Add Health wave IV items, "I ..." phrasing): independent confirmation of the same
  20-item ordering and factor assignment.
Per-domain counts = 4; reverse-keyed: N 2, E 2, O 3, A 2, C 2 (total 11), matching the paper's
statement that all scales are balanced 2/2 except Intellect/Imagination (3 negative, 1 positive).

## Instructions text
- Mini-IPIP: the standard IPIP instructions verbatim from
  https://ipip.ori.org/new_ipip-50-item-scale.htm (Donnellan et al. do not print instructions).
- IPIP-NEO-120: Johnson's printable form (OSF docx) begins "The following pages contain phrases
  describing people's behaviors. Please use the rating scale next to each phrase to describe how
  accurately each statement describes you." followed by the same three standard IPIP sentences
  ("Describe yourself as you generally are now ... absolute confidence."). The YAML uses those two
  Johnson sentences + the standard IPIP block (including its final "Indicate for each statement
  whether it is 1. Very Inaccurate ..." sentence). Johnson's paper-form-specific sentences about
  marking circles with a cross were omitted. Johnson's printable form abbreviates the anchors to
  "Inaccurate / Moderately Inaccurate / Neither / Moderately Accurate / Accurate"; the YAML uses
  the full standard labels, which DAT120.doc confirms were used for the online data.

## Norms
- IPIP-NEO-120: `norms` holds the 8 sex x age norm sets (Males/Females; 10-20, 21-40, 41-60,
  61-95) from sheets NS1-NS8 of Johnson's OSF `IPIP-NEO-120 Scoring Tool.xls`, domain rows
  "E (24)" etc. Metric = SUM of 24 items (`metric: "sum"`). Sample sizes per norm set are NOT
  stated in the workbook; they are presumably from Johnson's Internet sample but this is not
  documented in the file. Johnson (2014) itself reports no domain means/SDs (only alphas,
  correlations and loadings). Third-party ports of Johnson's web scorer (e.g. kholia/IPIP-NEO-PI)
  contain slightly different numbers; those were NOT used.
- Mini-IPIP: Donnellan et al. (2006) Table 1, Mini-IPIP columns, Studies 1 (N = 2,663) and
  2 (N = 329); metric = per-item mean on the 1-5 scale (`metric: "mean_1_5"`).

## Wording variants found (all resolved; item numbers are IPIP-NEO-120 administration numbers)
- Item 58 (O6, +): "Believe that there is no absolute right OR wrong." in Johnson's OSF key,
  printable form, scoring tool and the 2014 paper; "... right AND wrong." on the ipip.ori.org
  120- and 300-item key pages and in the Alheimsins mirror. YAML uses "or" (Johnson's
  administered version, 4 first-party sources). Flag if strict ipip.ori.org wording is wanted.
- Item 32 (E1, +): "Feel comfortable around people." in Johnson's OSF key, the 2014 paper and
  ipip.ori.org; "Feel comfortable around other people." in Johnson's printable form and scoring
  tool. YAML uses "around people." (item-pool wording).
- Item 33 (O1, +): "Enjoy wild flights of fantasy." everywhere except the scoring tool's
  "flights of fancy". YAML uses "fantasy".
- The paper's Table 1 and the mirror omit final periods; the YAML keeps the periods used on
  ipip.ori.org and in Johnson's key/form.

## Unverified / uncertain
- Sample N behind each IPIP-NEO-120 norm set (not in the workbook).
- Johnson's online form may have used the shorter anchor labels; the YAML uses the standard
  five labels (as in DAT120.doc and the IPIP administration page).
- Mini-IPIP fifth domain is labelled "Intellect/Imagination" by the authors; it is stored under
  `id: openness` for cross-instrument consistency. Donnellan et al. score the fourth factor as
  Neuroticism (reverse of IPIP's Emotional Stability); the YAML follows the authors' keying.
- Everything else (all 140 item texts, orders, facet/domain assignments and +/- keys) was
  verified against at least two independent sources.


# Sources and verification notes: BFI-2, SD3, Dirty Dozen

Files: `bfi2.yaml`, `sd3.yaml`, `dirty_dozen.yaml` (this directory). Raw fetched PDFs/DOC/XLSX and their
text extractions are in `../raw/`. All item text was transcribed from downloaded primary documents
(parsed locally with pypdf / olefile / openpyxl), not from memory.

## Scoring rules (all three instruments)
- Reverse-keyed items: `x' = (min + max) - x` (BFI-2 and SD3: `6 - x`; Dirty Dozen has no reversals).
- Domain (and BFI-2 facet) score = mean of the item scores on that scale.
- BFI-2: 5 domains x 12 items, 15 facets x 4 items; each domain has 6 reverse-keyed items, each facet 2.
- SD3: 3 subscales x 9 items; 5 reversals (Narcissism 11, 15, 17; Psychopathy 20, 25); none in Machiavellianism.
- Dirty Dozen: 3 subscales x 4 items; no reversals; composite = mean of all 12.

## BFI-2
URLs used
- https://www.colby.edu/academics/departments-and-programs/psychology/research-opportunities/personality-lab/the-bfi-2/
  (Cloudflare-gated for direct fetch; text obtained via a read-only text proxy). Verified license wording and the
  list of official downloads (bfi2-form.pdf, bfi2-item-list.pdf, bfi2-descriptives.xlsx, Soto_John_2017.pdf, ...).
- https://www.colby.edu/wp-content/uploads/2013/08/bfi2-form.pdf - official self-report form (PDF title
  "BFI-2 Self-report form.docx", creator cjsoto, 2017-06-28). PRIMARY source for instructions, scale labels,
  all 60 items (with terminal periods) and the domain/facet scoring key.
- https://www.colby.edu/wp-content/uploads/2013/08/bfi2-item-list.pdf - official item list grouped by domain/facet
  with `r` markers; cross-check 2 (all 60 items and keys identical to the form).
- https://www.colby.edu/wp-content/uploads/2013/08/Soto_John_2017.pdf - the JPSP article; Appendix (items, key)
  = cross-check 3; Table 5 = norms (Study 3 Internet N=1,000 and student N=459 samples).
- https://psibeta.org/wp-content/uploads/2021/02/Soto-Oliver-2017.pdf - PsycTESTS record (doi:10.1037/t64008-000);
  cross-check 4 and source of the PsycTESTS permissions text.
- https://www.colby.edu/wp-content/uploads/2024/03/bfi2-descriptives.xlsx - official descriptives, N=3,071 US adults.
- https://lcbc-uio.github.io/questionnaires/articles/bfi-2.html - R-package scoring key only (matches).
Verified: 60/60 items identical across form, item list, JPSP Appendix and PsycTESTS, except that the JPSP/PsycTESTS
versions omit terminal periods and print "abstract Ideas", "Enthusiasm", "new Ideas" with stray capitals; the
official form wording (lower-case, with periods) is used. Item 59 shows a double space in the form PDF
("temperamental,  gets"), single in the item list; single space used.
License (verbatim): Colby page - "The BFI-2 items are copyright 2015 by Oliver P. John and Christopher J. Soto.
Permission is granted for personal and research use of the BFI-2." Form footer - "BFI-2 items copyright 2015 by
Oliver P. John and Christopher J. Soto." PsycTESTS - "Test content may be reproduced and used for non-commercial
research and educational purposes without seeking written permission. Distribution must be controlled ... Always
include a credit line that contains the source citation and copyright owner ..." (full text in bfi2.yaml).
NOTE: the phrase "freely available for research use" did not appear verbatim on the page as fetched; the wording
above is what the page actually says.
Norms: (1) Soto & John 2017 Table 5, Internet sample N=1,000 combined-gender M/SD, domains + facets; (2) same table,
student sample N=459 (combined values estimated for equal gender); (3) bfi2-descriptives.xlsx N=3,071 (page text:
"Descriptive statistics for the BFI-2 (from the representative US adult samples used in Soto, 2019)"; Soto 2019 =
Psychological Science 30(5), 711-727, doi:10.1177/0956797619831612). All are item-mean metrics on 1-5.

## SD3
URLs used
- https://www2.psych.ubc.ca/~dpaulhus/Paulhus_measures/SD3.1.1.doc - author-distributed "SD3.1.1 - 27 items"
  (dated May 2014). PRIMARY source: instructions, scale labels, 27 items, R markers, scoring text, norms (N=387).
- https://www2.psych.ubc.ca/~dpaulhus/research/DARK_TRAITS/ARTICLES/ASSESST.2014.with.Jones.pdf - Jones & Paulhus
  (2014) Assessment 21(1):28-41; Appendix (items, R markers, anchors) = cross-check 1; Table 3 = gender norms;
  response format "1 (strongly disagree) to 5 (strongly agree)", subscales "formed by averaging the items".
- https://www.psytoolkit.org/survey-library/short-dark-triad.html - cross-check 2 (27 items identical to SD3.1.1;
  reversals 11, 15, 17, 20, 25); source of the PsyToolkit permission sentence.
- https://www2.psych.ubc.ca/~dpaulhus/Paulhus_measures/ - Paulhus measures index; license wording for its
  "In the Public Domain" section: "The following questionnaires are available without permission. Feel free to
  download and use as needed." The page now lists SD4 (not SD3) there; SD3.1.1.doc is still hosted in that directory.
- https://openpsychometrics.org/tests/SD3/ and https://www.millisecond.com/library/sd3 - confirm 27 items / 5 reversals only.
Verified: 25/27 items identical between SD3.1.1, the 2014 Appendix and PsyToolkit. Discrepancies:
- Item 7: SD3.1.1/PsyToolkit "...because they don't need to know." vs Appendix "...to preserve your reputation."
- Item 8: SD3.1.1/PsyToolkit "benefit you, not others." vs Appendix "benefit yourself, not others."
  SD3.1.1 (author's current distribution) wording is used; Appendix wording stored in `alt_text`.
- Item 26 has no terminal period in either source (transcribed as-is). Curly apostrophes normalized to straight.
- Scale labels: SD3.1.1 "Strongly Disagree / Disagree / Neither Agree nor Disagree / Agree / Strongly Agree";
  Appendix "Disagree strongly / Disagree / Neither agree nor disagree / Agree / Agree strongly". SD3.1.1 used.
License: no explicit statement in SD3.1.1 or the article (article text (c) SAGE). Availability inferred from the
author hosting the file for download and PsyToolkit's note ("the SD3 can be used for research, but you need to
acknowledge the authors and their research paper"). Treat as free for non-commercial research with citation; UNVERIFIED
as a formal license.
Norms: SD3.1.1 sheet, 387 undergraduates: Mach 3.1 (.76), Narc 2.8 (.88), Psych 2.4 (1.0), alphas .78/.77/.80.
Jones & Paulhus 2014 Table 3 (MTurk, 5-point item means, by gender): Study 1 N=489 (41-item pool), Study 2 N=279,
Study 3 N=230 - see sd3.yaml. No combined-gender means are reported in the article.

## Dirty Dozen
URLs used
- https://www.gdwebster.com/uploads/1/2/1/8/121851337/dtdd.pdf - Jonason & Webster (2010) Psychological Assessment
  22(2):420-432, hosted by co-author G. D. Webster. PRIMARY source: Tables 1, 2, 7, 8, 9 and Study 1-4 methods.
- https://library.scottbarrykaufman.com/uploads/2013/08/jonason-et-al-2013.pdf - Jonason, Kaufman, Webster & Geher
  (2013) Individual Differences Research 11(2):81-90, Table 1 lists the 12 items = cross-check 1.
- https://www.ebi.ac.uk/europepmc/webservices/rest/PMC4782707/fullTextXML - Kajonius, Persson, Rosenberg & Garcia
  (2016) PeerJ 4:e1748 (CC BY): items = cross-check 2; norms N=3,698 on a 7-point scale.
- https://www.ebi.ac.uk/europepmc/webservices/rest/PMC5591383/fullTextXML - Persson et al. (2017) Data in Brief,
  Swedish DTDD: items = cross-check 3; notes Jonason has used 5-, 7- and 9-point formats across studies.
- https://www.ebi.ac.uk/europepmc/webservices/rest/PMC4811972/fullTextXML (Polish version) and
  https://www.ebi.ac.uk/europepmc/webservices/rest/PMC8698221/fullTextXML (Belgian version) - item cross-checks;
  the Belgian paper claims the English original is 5-point (contradicted by the 2010 article, see below).
- https://en.wikipedia.org/wiki/Dark_Triad_Dirty_Dozen - states 7-point; no items.
Verified: 12/12 items match across the 2010 Table 8, Jonason et al. 2013, Kajonius 2016, Persson 2017.
Wording notes: (a) Item 3 is printed "I have use flattery to get my way." (sic) in 2010 Tables 2 and 8 and copied
verbatim by Kajonius/Persson, but "I have used flattery to get my way." in 2010 Table 1 and Jonason et al. 2013;
grammatical form used, sic form in `alt_text`. (b) Item 6 was "I tend to not be too concerned with morality or the
morality of my actions." in Studies 1-3 and revised to "I tend to be unconcerned with the morality of my actions." in
Study 4; the authors state "We encourage researchers to use the items listed in Table 8" (Study 4 wording used).
Response scale in the original article: Studies 3 and 4 explicitly used 9 points - Study 3 "All measures used a
response scale from 1 (strongly disagree) to 9 (strongly agree)"; Study 4 (final items) "Participants responded using
a scale from 1 (disagree strongly) to 9 (agree strongly)". The article does NOT state the response format used for the
22 candidate items in Studies 1-2. dirty_dozen.yaml therefore uses 1-9 with endpoint labels only; alternatives
(7-point: Kajonius 2016, Wikipedia; 5-point: Jonason et al. 2013, Belgian version) are recorded in `alternative_scales`.
No verbatim respondent instructions are printed in the article; a generic agreement instruction is supplied.
License: none stated in the article ((c) APA); items are reproduced in CC BY papers. UNVERIFIED as a formal license.
Norms: 2010 Study 4 Table 9 (N=470 undergraduates, 9-point): Mach 3.78 (1.63), Psych 2.47 (1.44), Narc 4.88 (1.80),
composite 3.71 (1.30); alphas .79/.77/.84. Kajonius et al. 2016 (N=3,698, 7-point): Mach 3.00 (1.41),
Psych 2.42 (1.26), Narc 3.55 (1.44).

## Unverified / uncertain
- BFI-2: could not load the Colby HTML page directly (Cloudflare); license text came via a text proxy of that page.
- SD3: license is inferred (see above); items 7/8 wording differs between the author's SD3.1.1 file and the journal Appendix.
- SD3: the SD3.1.1 norms sheet does not describe the sample beyond "387 undergraduate students".
- Dirty Dozen: original response format for Studies 1-2 not stated; item 3 typo; no verbatim instructions; no license.
- Schema additions beyond the requested schema: `alt_text` (SD3, DD items), `facets:` under BFI-2 norms,
  `alternative_scales` (DD). Remove if strict schema conformance is required.
