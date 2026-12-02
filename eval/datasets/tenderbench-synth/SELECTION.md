# Pack selection: tenderbench-synth

**REAL tenders, SYNTHETIC suppliers.** The notices below are real Find a Tender notices (Open Government Licence). No supplier in this dataset is real.

Written by `scripts/select_packs.py`. 24 of 24 candidate procurements chosen; 24 carry a real F14 correction. Requirement counts are unknown until `eval extract` has run; the 10-25 preference is checked then.

| Notice | OCID | Category | Lots | Deadline | Amendments | Split |
| --- | --- | --- | --- | --- | --- | --- |
| [026166-2023](https://www.find-tender.service.gov.uk/Notice/026166-2023) | `ocds-h6vhtk-03fa08` | goods | 1 | 2023-10-10 | 029575-2023 | development |
| [021384-2023](https://www.find-tender.service.gov.uk/Notice/021384-2023) | `ocds-h6vhtk-03e9d3` | services | 1 | 2023-08-25 | 029508-2023 | development |
| [026000-2023](https://www.find-tender.service.gov.uk/Notice/026000-2023) | `ocds-h6vhtk-03f992` | works | 1 | 2023-10-04 | 029214-2023 | development |
| [026609-2023](https://www.find-tender.service.gov.uk/Notice/026609-2023) | `ocds-h6vhtk-03fb2f` | goods | 1 | 2023-10-13 | 030040-2023 | development |
| [026382-2023](https://www.find-tender.service.gov.uk/Notice/026382-2023) | `ocds-h6vhtk-03fa93` | services | 14 | 2023-10-13 | 029938-2023 | test |
| [026847-2023](https://www.find-tender.service.gov.uk/Notice/026847-2023) | `ocds-h6vhtk-03fbd1` | works | 1 | 2023-12-04 | 029665-2023 | test |
| [030166-2023](https://www.find-tender.service.gov.uk/Notice/030166-2023) | `ocds-h6vhtk-040b88` | goods | 1 | 2023-11-15 | 031747-2023 | test |
| [026537-2023](https://www.find-tender.service.gov.uk/Notice/026537-2023) | `ocds-h6vhtk-03e4c6` | services | 3 | 2023-10-05 | 029056-2023 | test |
| [027655-2023](https://www.find-tender.service.gov.uk/Notice/027655-2023) | `ocds-h6vhtk-040204` | works | 2 | 2023-10-27 | 029049-2023 | test |
| [031292-2023](https://www.find-tender.service.gov.uk/Notice/031292-2023) | `ocds-h6vhtk-040e74` | goods | 4 | 2023-11-24 | 031307-2023 | test |
| [026560-2023](https://www.find-tender.service.gov.uk/Notice/026560-2023) | `ocds-h6vhtk-03cf75` | services | 5 | 2023-10-18 | 029161-2023 | test |
| [028120-2023](https://www.find-tender.service.gov.uk/Notice/028120-2023) | `ocds-h6vhtk-04033a` | works | 1 | 2023-10-25 | 029198-2023 | test |
| [026835-2023](https://www.find-tender.service.gov.uk/Notice/026835-2023) | `ocds-h6vhtk-03fbc9` | services | 1 | 2023-10-08 | 030137-2023 | test |
| [029555-2023](https://www.find-tender.service.gov.uk/Notice/029555-2023) | `ocds-h6vhtk-033cc5` | works | 4 | 2023-12-01 | 029689-2023 | test |
| [027235-2023](https://www.find-tender.service.gov.uk/Notice/027235-2023) | `ocds-h6vhtk-03fcc2` | services | 2 | 2023-10-17 | 030095-2023 | test |
| [031065-2023](https://www.find-tender.service.gov.uk/Notice/031065-2023) | `ocds-h6vhtk-040dcc` | works | 4 | 2023-11-20 | 031188-2023 | test |
| [027263-2023](https://www.find-tender.service.gov.uk/Notice/027263-2023) | `ocds-h6vhtk-03a2ee` | services | 11 | 2023-10-23 | 029261-2023 | test |
| [027979-2023](https://www.find-tender.service.gov.uk/Notice/027979-2023) | `ocds-h6vhtk-03a407` | services | 4 | 2023-10-23 | 030154-2023 | test |
| [028282-2023](https://www.find-tender.service.gov.uk/Notice/028282-2023) | `ocds-h6vhtk-04039f` | services | 3 | 2023-10-26 | 030358-2023 | test |
| [029159-2023](https://www.find-tender.service.gov.uk/Notice/029159-2023) | `ocds-h6vhtk-04079b` | services | 1 | 2023-11-03 | 029197-2023 | test |
| [029516-2023](https://www.find-tender.service.gov.uk/Notice/029516-2023) | `ocds-h6vhtk-04088f` | services | 1 | 2023-10-27 | 029733-2023 | test |
| [029613-2023](https://www.find-tender.service.gov.uk/Notice/029613-2023) | `ocds-h6vhtk-0408cd` | services | 1 | 2023-11-06 | 030561-2023 | test |
| [029642-2023](https://www.find-tender.service.gov.uk/Notice/029642-2023) | `ocds-h6vhtk-03b7e2` | services | 3 | 2023-11-17 | 029646-2023 | test |
| [029731-2023](https://www.find-tender.service.gov.uk/Notice/029731-2023) | `ocds-h6vhtk-040a71` | services | 2 | 2023-11-08 | 030252-2023 | test |

## Documents to download by hand

The release lists these documents, but they sit on buyer portals that need a login or refuse automated requests (HTTP 403). Download each one in a browser, save it under `packs/<notice>/docs/`, and add `"<url>": "packs/<notice>/docs/<file>"` to that pack's `documents` map. Do not script around the portal.

- **026166-2023** (705616451 - Provision and Fixing of Military Pattern Memorials for Armed Forces ): portal https://contracts.mod.uk/esop/guest/go/opportunity/detail?opportunityId=56804; notice https://www.find-tender.service.gov.uk/Notice/026166-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **021384-2023** (LCC Print and Distribution of County News): portal https://procontract.due-north.com; notice https://www.find-tender.service.gov.uk/Notice/021384-2023
- **026000-2023** (UHD - Chiller Resilience at Poole General Hospital): portal https://health-family.force.com/s/Welcome; notice https://www.find-tender.service.gov.uk/Notice/026000-2023
- **026609-2023** (UKRI-3103 DQW Warm Magnetic Shields (WMS)): portal https://www.delta-esourcing.com/tenders/UK-UK-Swindon:-Laboratory%2C-optical-and-precision-equipments-%28excl.-glasses%29./2682N2AX69; notice https://www.find-tender.service.gov.uk/Notice/026609-2023
- **026382-2023** (T23-065ENV Provision of Materials Processing Services for Recycling of Source Se): portal https://etendersni.gov.uk/epps; notice https://www.find-tender.service.gov.uk/Notice/026382-2023
  - economicSelectionCriteria `economic3`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical3`: no URL in the release (portal only)
- **026847-2023** (HRA M&T Design and Build Contract): portal https://procontract.due-north.com/Advert/Index?advertId=2127453b-9b50-ee11-8124-005056b64545; notice https://www.find-tender.service.gov.uk/Notice/026847-2023
- **030166-2023** (Supply of Vessel): portal http://www.publiccontractsscotland.gov.uk; notice https://www.find-tender.service.gov.uk/Notice/030166-2023
- **026537-2023** (Safeguarding Support for Covid-19 Inquiry): portal https://crowncommercialservice.bravosolution.co.uk; notice https://www.find-tender.service.gov.uk/Notice/026537-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **027655-2023** (Replacement of Aeronautical Ground Lighting (AGL)): portal http://www.publiccontractsscotland.gov.uk; notice https://www.find-tender.service.gov.uk/Notice/027655-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **031292-2023** (NHS Branded Medicines Framework for North of England and Midlands and East of En): portal https://health-family.force.com/s/Welcome; notice https://www.find-tender.service.gov.uk/Notice/031292-2023
- **026560-2023** (Locality and Intensive Family Support Services): portal https://www.publictendersscotland.publiccontractsscotland.gov.uk; notice https://www.find-tender.service.gov.uk/Notice/026560-2023
- **028120-2023** (Lift Modernisation Programme): portal https://www.mytenders.co.uk; notice https://www.find-tender.service.gov.uk/Notice/028120-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **026835-2023** (Travel Management Services): portal https://www.wfd.org/vacancy-supplier/invitation-tender-travel-management-company; notice https://www.find-tender.service.gov.uk/Notice/026835-2023
- **029555-2023** (Network Rail Eastern Midland Main Line Electrification Partnership Framework): portal https://networkrail.bravosolution.co.uk/esop/guest/go/opportunity/detail?opportunityId=57084; notice https://www.find-tender.service.gov.uk/Notice/029555-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **027235-2023** (The Provision of Building Trades and Drivers Agency Services): portal http://publiccontractsscotland.gov.uk; notice https://www.find-tender.service.gov.uk/Notice/027235-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **031065-2023** (Small Works Build Higher Framework): portal https://in-tendhost.co.uk/universityofbirmingham/aspx/Home; notice https://www.find-tender.service.gov.uk/Notice/031065-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **027263-2023** (UKRI-2814 Optical System Design and Analysis Services): portal not stated; notice https://www.find-tender.service.gov.uk/Notice/027263-2023
- **027979-2023** (Security Services and Cash Collection): portal https://www.publictendersscotland.publiccontractsscotland.gov.uk/; notice https://www.find-tender.service.gov.uk/Notice/027979-2023
- **028282-2023** (Ceredigion Tree Works Framework 2023): portal https://etenderwales.bravosolution.co.uk/; notice https://www.find-tender.service.gov.uk/Notice/028282-2023
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **029159-2023** (Address Tracing and Mortality Screening – Member Data Services): portal https://www.publictendersscotland.publiccontractsscotland.gov.uk/esop/pts-host/public/pts/web/login.html; notice https://www.find-tender.service.gov.uk/Notice/029159-2023
- **029516-2023** (Waverley Education Foundation ~ Catering Tender): portal not stated; notice https://www.find-tender.service.gov.uk/Notice/029516-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
- **029613-2023** (Computer Aided Dispatch System (CAD) for Northern Ireland Ambulance Service (NIA): portal https://etendersni.gov.uk/epps; notice https://www.find-tender.service.gov.uk/Notice/029613-2023
- **029642-2023** (2023 -  Aberdeen City - Whole Family Support Services): portal http://www.publictendersscotland.publiccontractsscotland.gov.uk; notice https://www.find-tender.service.gov.uk/Notice/029642-2023
- **029731-2023** (Discharge to Assess  Block Bed Contract): portal not stated; notice https://www.find-tender.service.gov.uk/Notice/029731-2023
  - economicSelectionCriteria `economic1`: no URL in the release (portal only)
  - technicalSelectionCriteria `technical1`: no URL in the release (portal only)
