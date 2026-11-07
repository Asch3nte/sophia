# Administratif et banque en Belgique avec un agent IA auto-hébergé (état nov. 2026)

Recherche du 2026-11-04. Recentrée sur la **Belgique** à la demande du coordinateur ; le nom du fichier mentionne encore « france » mais le contenu porte sur la Belgique. Le cadre DSP2/PSD2 et les outils auto-hébergés valent pour toute l'UE. Plusieurs pages officielles ont renvoyé une erreur 403 (docs Firefly III) ou ne publient pas de tarifs (Ponto, Powens, Bridge), ce qui est signalé dans les « Gaps ». Ce qui vient de connaissances antérieures non revérifiées ici est classé en « Inferences » ou en « Gaps », jamais en « Cited Findings ».

## Q1 — Accès bancaire pour un particulier sous DSP2 (Belgique) : agrégateurs, banques, limites, temps réel

### Takeaway
Pour un particulier en Belgique, en novembre 2026, la voie gratuite et conforme est **Enable Banking en « restricted mode »**. Ses CGU autorisent l'usage personnel par un particulier, sur ses propres comptes liés, et il couvre BNP Paribas Fortis, KBC/CBC, Belfius, ING, Argenta et Crelan, avec authentification itsme ou app-to-app. **GoCardless Bank Account Data** n'accepte plus de nouveaux comptes depuis juillet 2025. **Ponto (Isabel/Ibanity)**, Powens, Tink et Bridge sont des offres B2B, sans formule publique pour particuliers. Le vrai temps réel est impossible via un AISP : les accès sans l'utilisateur sont plafonnés à 4 par 24 h. On ne s'en approche qu'avec une banque qui offre une API personnelle avec webhooks (bunq, banque néerlandaise disponible en Belgique) ou en analysant les notifications.

### Cited Findings
**Enable Banking (Finlande, AISP/PISP agréé) — choix principal**
- CGU : « Use of the API in the Production Environment is limited to Linked Accounts and is available solely for evaluation purposes or for the personal use of private individuals. The number of Linked Accounts per Application may be limited. » — [Enable Banking Terms](https://enablebanking.com/terms)
- **Couverture belge** : BNP Paribas Fortis, KBC Group (KBC, CBC, KBC Brussels), Belfius, ING, Argenta, Crelan, ainsi que Bank Van Breda, BBVA et Wise. Keytrade n'apparaît pas sur la page. Les parcours d'autorisation sont surtout par redirection, avec app-to-app sur mobile. Par banque :
  - Argenta : app Argenta, sinon Digipass ou itsme.
  - Belfius : Belfius Mobile, sinon itsme ou lecteur de carte.
  - BNP Paribas Fortis : itsme ou lecteur de carte.
  - ING : app ING, sinon itsme (par défaut), lecteur, QR ou méthodes Isabel.
  - KBC : apps KBC/CBC, mais l'app-to-app ne s'enclenche pas automatiquement.
- **Limites par banque** : KBC et Crelan ne donnent **pas accès aux comptes de cartes de crédit**, et chez KBC il faut choisir l'usage privé ou professionnel lors de l'authentification. Bank Van Breda n'autorise qu'un seul consentement AIS actif par utilisateur et par prestataire tiers (TPP). Chez Wise, l'historique complet n'est disponible que dans les 90 jours suivant un nouveau consentement. Toutes les banques belges acceptent l'initiation de virements SEPA (SCT) ; le SEPA instantané (SCT Inst) n'est pas encore généralisé. — [Enable Banking, Open Banking Specifics in Belgium](https://enablebanking.com/docs/markets/be/)
- En restricted mode, l'API ne renvoie que les comptes préalablement liés dans le portail Enable Banking. Le sandbox est gratuit. Au-delà de l'usage personnel, la tarification se fait au volume, avec un minimum mensuel, et sur devis. — [Firefly III tutorial EB](https://docs.firefly-iii.org/tutorials/data-importer/eb/) ; [Open Banking Tracker, free APIs](https://www.openbankingtracker.com/guides/free-open-banking-apis)
- Mise en place dans Actual Budget : créer une application « Production » avec une URL de redirection en https, lier les comptes, récupérer l'App ID et la clé `.pem`. La fonction y est encore **expérimentale** (issue #7799) et peut nécessiter les images `nightly`. — [Actual Budget, Enable Banking](https://actualbudget.org/docs/advanced/bank-sync/enable-banking)
- D'après une page tierce, il faut réautoriser l'accès environ tous les 6 mois. — [bridgebank-website](https://bridgebank-website.pages.dev/getting-started.html)

**GoCardless Bank Account Data (ex-Nordigen)**
- Plus de nouveaux comptes depuis juillet 2025 ; les comptes existants continuent de fonctionner. — [Actual Budget docs, GoCardless](https://actualbudget.org/docs/advanced/bank-sync/gocardless/)
- Firefly III indique que GoCardless « shifting away » de ces produits et que l'accès API devient payant (point obtenu par le résumé de recherche, la page renvoyant 403). — [Firefly III, third-party providers](https://docs.firefly-iii.org/how-to/data-importer/import/third-party-providers/)
- Le service tourne encore pour les clients existants : incident sur les autorisations Starling en mai 2026. — [isdown](https://isdown.app/status/gocardless-bank-account-data/incidents/587177-starling-authorisation-issues)

**Ponto (Isabel Group / Ibanity) — acteur belge**
- Ponto Connect est présenté comme une API pour que les **éditeurs de logiciels** intègrent Ponto à leurs produits. Ponto est décrit comme un service tiers payant qui permet aux entreprises et aux professionnels de connecter leurs comptes, et vise les comptes professionnels. Aucune tarification pour particuliers n'a été trouvée. Le consentement se renouvelle depuis le site Ponto (cas d'Odoo). — [myponto.com, Customer Paying Model](https://myponto.com/?p=93) ; [Ibanity, Ponto for SaaS](https://campaigns.ibanity.com/connect-bank-accounts-to-your-software-with-pontos-api-integrations-for-saas-providers) ; [Odoo documentation commit](https://github.com/odoo/documentation/commit/2da82f1b9cd3e3164adb258418610fbc25cda65e)
- Il existe des clients communautaires : ponto-node (clé API) et ponto-cli en Go. — [GitHub ponto-node](https://github.com/Tstassin/ponto-node) ; [pkg.go.dev ponto-cli](https://pkg.go.dev/github.com/dedene/ponto-cli/internal/api)

**Powens, Bridge, Tink, Salt Edge, SimpleFIN**
- Powens : il faut une application cliente et des webhooks ; le sandbox est limité à 30 appels par minute ; pas de tarif public. — [Powens Quick Start](https://docs.powens.com/documentation/integration-guides/quick-start) ; [Powens fair usage](https://docs.powens.com/api-reference/overview/fair-usage-policy)
- Le partenariat gratuit Salt Edge/Spectre avec Firefly III a pris fin le 31 octobre 2025. SimpleFIN est payant et vise surtout l'Amérique du Nord. — [Firefly III third-party providers](https://docs.firefly-iii.org/how-to/data-importer/import/third-party-providers/) ; [SSD Nodes](https://www.ssdnodes.com/learn/self-hosted-budgeting-apps)
- Une liste d'agrégateurs couvrant la Belgique est publiée par Open Banking Tracker. — [Open Banking Tracker, Belgium aggregators](https://openbankingtracker.com/country/belgium/aggregators)

**Règles DSP2 (RTS 2018/389, amendé en 2022) — UE**
- L'article 36(5)(b) limite l'accès AISP **sans l'utilisateur présent à 4 fois par 24 h**. Les requêtes manuelles de l'utilisateur ne comptent pas. — [EBA, réponse 29286](https://www.eba.europa.eu/eba-response/29286)
- La SCA, auparavant à refaire tous les 90 jours, passe à **180 jours**, et le nouvel article 10a rend l'exemption obligatoire pour l'accès via un AISP (rapport final de l'EBA, 5 avril 2022). — [EBA Final Report 2022 (PDF)](https://www.it-finanzmagazin.de/wp-content/uploads/2022/04/Final-Report-on-the-amendment-of-the-RTS-on-SCACSC.pdf) ; [Vixio](https://vixio.com/insights/pc-90-becomes-180-eba-makes-key-sca-change)

**PSD3 / PSR (à venir)**
- Accord politique provisoire le 27 novembre 2025. Les textes de compromis auraient été publiés vers avril 2026. Le texte prévoit un **tableau de bord des permissions** open banking dans chaque banque, avec révocation, et la suppression de l'exemption « fallback interface ». Application 21 mois après l'entrée en vigueur ; les estimations vont de 2027 à 2028 et les sources divergent. — [Hogan Lovells](https://www.hoganlovells.com/en/publications/final-texts-for-psd3-and-psr-awaited-as-european-parliament-and-council-of-eu-announce-provisional) ; [Mondaq](https://www.mondaq.com/ireland/financial-services/1782218/psd3-and-psr-final-compromise-texts-published)

**Banque avec API personnelle et webhooks : bunq**
- Clé API personnelle générée depuis l'application, sans parcours de consentement ; sandbox gratuit. Callbacks (webhooks) en HTTPS, POST signé, configurés par « notification filters ». En production, les appels viennent de 185.40.108.0/22 et sont abandonnés après le 6ᵉ essai ; les échecs sont listables et relançables. — [bunq getting started](https://doc.bunq.com/basics/getting-started) ; [bunq callbacks](https://doc.bunq.com/basics/callbacks-webhooks)

**Scraping (Woob, Kresus) et relevés**
- Woob : aucune information trouvée sur des modules belges (Belfius, ING.be, BNP Paribas Fortis, KBC) en 2026. Les tickets récents portent sur des banques françaises : Boursorama sous Woob 3.7 en août 2025, 2FA redemandée en boucle chez BPCE. — [Woob issue 788](https://gitlab.com/woob/woob/-/issues/788) ; [Woob work item 624](https://gitlab.com/woob/woob/-/work_items/624)
- Kresus (AGPLv3, s'appuie sur Woob) : version 0.25.0 sur Arch au 2026-07-19 ; dépend de la couverture Woob, donc d'un intérêt limité en Belgique. — [Arch package kresus](https://archlinux.org/packages/extra/x86_64/kresus/)
- Pour l'import manuel ou semi-automatique, la librairie PHP codelicious/php-belgianbankstatement-parser lit les formats **CODA, MT940 et CSV** de BNP Paribas, Belfius, KBC et ING. — [Packagist](https://packagist.org/packages/codelicious/php-belgianbankstatement-parser)

### Inferences
- Chaîne recommandée pour la Belgique : Enable Banking en restricted mode → Firefly III Data Importer (ou Actual) → l'agent qui interroge l'API ou le MCP de Firefly. Comptez environ 4 synchronisations automatiques par jour et une réautorisation itsme tous les 180 jours environ. Si la carte de crédit est chez KBC ou Crelan, ses dépenses n'arrivent pas par l'API : il faut importer le relevé de carte (PDF ou CSV) ou repérer le débit mensuel global.
- Pour s'approcher du temps réel, plusieurs pistes, dont aucune n'a été confirmée par une source ici :
  - relayer les notifications push des apps bancaires (KBC Mobile, Belfius, ING…) vers un webhook, via une app Android de transfert de notifications ;
  - analyser les e-mails d'alerte, si la banque en envoie ;
  - utiliser un compte bunq pour les dépenses carte, ce qui donne de vrais webhooks.
- Les « webhooks » des agrégateurs signalent la fin d'une synchronisation, pas un paiement au moment où il a lieu.

### Gaps
- Aucune offre Ponto pour particuliers n'a été trouvée ; la page tarifs de myponto.com n'est pas apparue. Il faudrait vérifier directement si la formule « Ponto » d'Isabel reste ouverte aux indépendants ou particuliers.
- Keytrade Bank : couverture Enable Banking et API non vérifiées.
- Aucune source sur des API personnelles ou des webhooks chez les banques belges (KBC, Belfius, BNP Paribas Fortis, ING, Argenta, Crelan, Keytrade), ni sur leurs notifications par e-mail.
- Le plafond de comptes liés en restricted mode n'est pas public. Les durées de consentement par banque belge ne figurent pas sur la page d'Enable Banking.
- Je n'ai pas vérifié dans le Journal officiel la date d'application de l'amendement 180 jours. De mémoire, il s'agit du règlement délégué 2022/2360, applicable depuis le 25 juillet 2023 ; non revérifié.

## Q2 — Compta perso auto-hébergée, connecteurs et serveurs MCP (UE)

### Takeaway
**Firefly III**, avec son Data Importer (Enable Banking depuis la v2.1.0, GoCardless pour les comptes existants, SimpleFIN, Spectre, CSV/CAMT), et **Actual Budget** (Enable Banking en expérimental) sont les socles les plus mûrs et ont des serveurs MCP communautaires. Maybe Finance est archivé, son fork communautaire s'appelle **Sure**.

### Cited Findings
- Le Firefly III Data Importer tourne dans un conteneur séparé et s'authentifie avec un personal access token. — [SSD Nodes](https://www.ssdnodes.com/learn/self-hosted-budgeting-apps)
- Enable Banking est pris en charge dans le Data Importer à partir de la v2.1.0 ; la documentation Firefly annonce plus de 2 500 banques via PSD2. — [newreleases.io, data-importer v2.1.0](https://newreleases.io/project/github/firefly-iii/data-importer/release/v2.1.0)
- Fournisseurs de synchronisation d'Actual : GoCardless, SimpleFIN, Pluggy.ai, Enable Banking. — [Railway, Actual](https://railway.com/deploy/actual-personal-finance)
- Serveurs MCP **Firefly III** : horsfallnathan/firefly-iii-mcp-server (Python 3.12+, AGPL-3.0, testé sur Firefly v6.x) ; LamPyrid (FastMCP, Apache-2.0, `FIREFLY_BASE_URL` et `FIREFLY_TOKEN`) ; un autre serveur annoncé dans la discussion #10396. — [GitHub horsfallnathan](https://github.com/horsfallnathan/firefly-iii-mcp-server) ; [LobeHub LamPyrid](https://lobehub.com/mcp/radcod3-lampyrid) ; [Firefly discussion #10396](https://github.com/orgs/firefly-iii/discussions/10396)
- Serveur MCP **Actual** : giorgiobrullo/actual-mcp, fork de s-stefanov/actual-mcp (opérations par lots, budgets, transactions planifiées). — [LobeHub actual-mcp](https://lobehub.com/mcp/giorgiobrullo-actual-mcp)
- **Maybe Finance** est archivé ; **Sure** (we-promise/sure) est un fork AGPLv3 auto-hébergeable sous Docker. — [GitHub we-promise/sure](https://github.com/we-promise/sure)

### Inferences
- Firefly III est la meilleure cible pour un agent : API REST complète, règles côté serveur, plusieurs serveurs MCP. Pour les comptes non couverts, comme la carte de crédit KBC, il accepte aussi des imports CSV ou CAMT.

### Gaps
- GnuCash et ezbookkeeping n'ont pas été évalués. La documentation Firefly était inaccessible (403). La maintenance des serveurs MCP n'a pas été auditée.

## Q3 — Factures et paiements en Belgique : Zoomit/Doccle, domiciliations, SPF Finances, énergie et eau

### Takeaway
Aucune administration ni aucun fournisseur belge examiné (SPF Finances, Engie, Luminus, Vivaqua, SWDE, Fluvius) ne propose d'API pour particuliers. Les factures arrivent par **Zoomit** (dans l'app bancaire), **Doccle**, e-mail ou espace client. Le paiement se fait par **domiciliation SEPA**, virement avec communication structurée, Zoomit ou MyMinfin. L'agent doit **surveiller et rapprocher** les paiements, pas payer lui-même.

### Cited Findings
- **Zoomit** est une initiative commune des banques belges. Les factures électroniques apparaissent dans la banque en ligne et se paient de là. Zoomit ne stocke que l'emplacement du document, l'émetteur, le destinataire et un identifiant, et archive les factures 18 mois (selon un guide ARAG). Le site de Zoomit mentionne une « API REST » destinée à l'intégration dans les **environnements de banque en ligne**, pas aux particuliers. — [ARAG, guide Zoomit (PDF)](https://www.arag.be/medien/pdf/zoomit_handleiding_fr.pdf) ; [zoomit.be](https://zoomit.be/?p=104) ; [KBC, Zoomit](https://www.kbc.be/particuliers/fr/produits/paiements/self-banking/zoomit.html) ; [BNP Paribas Fortis, Zoomit](https://www.bnpparibasfortis.be/fr/public/particuliers/banque-au-quotidien/paiements/moyens-de-paiement/zoomit)
- **Doccle et Zoomit** : chaque expéditeur choisit de partager sur l'une, l'autre ou les deux plateformes ; les statuts d'acceptation et de paiement sont synchronisés entre elles. Aucune documentation d'API Doccle pour particuliers n'a été trouvée. — [Doccle help, Doccle et Zoomit](https://help.doccle.be/hc/en-us/articles/21944588652177-I-use-Doccle-do-I-also-have-to-use-Zoomit) ; [Doccle help, expéditeurs sur les deux](https://help.doccle.be/hc/en-us/articles/21944871607057-Which-senders-share-their-documents-on-Doccle-AND-Zoomit)
- **SPF Finances** : on ne peut payer qu'en ligne via **MyMinfin**, par virement vers un compte officiel de structure **BEXX 6792 XXXX XXXX**, ou dans un Infocentre. Les dettes en cours se consultent dans MyMinfin, rubrique « Mes paiements ». Le SPF ne demande jamais de paiement par SMS, et de faux e-mails et SMS circulent en son nom. Un avertissement au moment du paiement peut simplement venir d'un nom bénéficiaire qui ne correspond pas. — [Forum for the Future, avertissement paiement SPF](https://blog.forumforthefuture.be/fr/article/que-faire-si-vous-recevez-un-avertissement-lors-dun-paiement-vers-le-spf-finances-/27736) ; [Forum for the Future, phishing SPF](https://blog.forumforthefuture.be/fr/article/courriels-et-sms-frauduleux-au-nom-du-spf-finances/7466) ; [Brussels Times](https://www.brusselstimes.com/57219/fake-emails-from-tax-authority-circulate-belgium-scam-dutch-french)
- L'avertissement-extrait de rôle (AER) est la notification d'imposition envoyée au contribuable, qui peut la contester. — [ULiège, réclamation fiscale (PDF)](https://orbi.uliege.be/bitstream/2268/313246/1/Colloque%20Com%20Droit%20public%20Barreau%20Li%c3%a8ge%20-%20R%c3%a9clamation%20administrative%20en%20mati%c3%a8re%20fiscale%20-%20PPT.pdf)
- **Engie (Belgique)** : la facture électronique est la seule facture officielle, et le client doit la télécharger et la conserver lui-même ; Engie propose Zoomit. **Luminus** : domiciliation et paiement en ligne, pas de Zoomit selon CallMePower. — [Engie BE (PDF)](https://assets.engie.be/image/upload/v1727776346/jcr_4041f334-81df-4316-a34c-0ede688c5ca1.pdf) ; [CallMePower, moyens de paiement](https://callmepower.be/fr/energie/guides/factures/moyen-paiement)
- **Vivaqua** : factures sur Doccle, mensuelles au lieu de trimestrielles, avec un crédit unique de 10 € pour le choix de Doccle ou de la domiciliation. **SWDE** : portail client (clientpm.swde.be) pour les factures, les relevés d'index et la domiciliation, avec connexion par e-mail ou **itsme**. Aucune API publique. — [BX1, Vivaqua/Doccle](https://bx1.be/?p=701863) ; [Doccle](https://doccle.be/?p=9963) ; [CallMePower, SWDE espace client](https://callmepower.be/fr/eau/distributeurs/swde/espace-client)
- **Fluvius (gestionnaire de réseau, Flandre)** : l'API de données de consommation (v3, la v1 ayant fermé en mars 2025) est réservée aux **fournisseurs de services énergétiques**, avec contrat d'accès et certificat. Fluvius a répondu à un particulier : « We do not yet offer an API for individuals », sans projet en ce sens (fil non daté). Pour un particulier, la voie est le **port P1** du compteur digital : à ouvrir dans mijn.fluvius.be (« Poortbeheer »), puis à lire localement (ESPHome, fluvius2mqtt, DSMR Reader, Home Assistant). — [Fluvius, API v3 (PDF)](https://partner.fluvius.be/sites/fluvius/files/2024-11/ontsluiten-van-verbruiksdata-via-api-v3.pdf) ; [HA community, Fluvius](https://community.home-assistant.io/t/fluvius-belgian-energy-provider-integration/526735/2) ; [peno64/slimmemeter wiki](https://github.com/peno64/slimmemeter/wiki) ; [fluvius2mqtt](https://www.github.com/smartathome/fluvius2mqtt)
- **Woob, documents (UE)** : la capability CapDocument sert à récupérer des documents. Les modules de factures connus visent surtout des fournisseurs **français** (EDF, Orange, Free, Bouygues), et la source date de 2018. — [Odoo community, Invoice Download Weboob](https://odoo-community.org/shop/account-invoice-download-weboob-3086?page=99)

### Inferences
- Approche réaliste pour la Belgique :
  1. Tout mettre en **domiciliation** quand c'est possible (énergie, eau, télécoms, éventuellement les impôts), ce qui laisse à l'agent un rôle de contrôleur.
  2. Ingérer les factures depuis les e-mails (IMAP → Paperless-ngx) et télécharger périodiquement celles des espaces clients et de Doccle. Aucune API n'existant, il faudrait un scraping navigateur avec itsme, que l'on ne peut pas automatiser sans l'humain.
  3. Rapprocher chaque facture du débit correspondant dans Firefly III, en exploitant la communication structurée belge (+++xxx/xxxx/xxxxx+++) comme clé de rapprochement.
  4. Alerter en cas d'échéance, d'écart ou de prélèvement absent.
- Zoomit vit dans l'app bancaire et n'est pas exposé via les API DSP2 : un agent ne peut pas le lire directement. Inférence, non vérifiée.
- Paiements initiés par l'agent : possibles via PISP (Enable Banking prend en charge l'initiation de virements SEPA dans toutes les banques belges), mais chaque paiement exige une SCA (itsme ou app). L'agent peut préparer le virement (IBAN, montant, communication structurée) ; l'humain le signe. Les faux e-mails au nom du SPF Finances illustrent le risque d'injection de prompt et de fausses factures, d'où l'intérêt de **vérifier le compte bénéficiaire** (BE.. 6792 ... pour le SPF).
- itsme est l'authentification principale (banques via Enable Banking, SWDE, et vraisemblablement MyMinfin via CSAM), et se valide sur le téléphone. Aucune automatisation sans l'humain n'est possible, et c'est voulu.

### Gaps
- Aucune source trouvée sur une API, un export ou une intégration Doccle pour particuliers, ni sur un scraper communautaire.
- Non vérifié : la domiciliation pour l'impôt des personnes physiques ou le précompte immobilier ; le format exact de la communication structurée sur l'AER ; l'existence d'une API MyMinfin ou Tax-on-web (rien trouvé, probablement aucune pour particuliers).
- Non vérifiés : Eneco, TotalEnergies BE, Mega, De Watergroep, Farys, CILE, et les gestionnaires de réseau ORES et Sibelga (accès aux données de compteur).
- Aucun module Woob belge confirmé.

## Q4 — Agenda, mail et documents : CalDAV, MCP, Paperless-ngx (UE)

### Takeaway
Les serveurs MCP CalDAV génériques sont nombreux et couvrent Nextcloud, Radicale et Baïkal. Paperless-ngx a plusieurs serveurs MCP communautaires. Pour Google Calendar, il faut un serveur dédié.

### Cited Findings
- **ni-c/caldav-mcp** : Nextcloud, Radicale, Baïkal, SOGo, Fastmail, iCloud ; testé en CI contre Radicale et Baïkal ; **ne prend pas en charge Google Calendar**. **calendar-mcp** (PyPI) : détection automatique de Nextcloud, compatible Radicale, mode lecture seule. **caldav-blade-mcp** : plusieurs serveurs à la fois, écriture désactivable. Nextcloud demande en général un mot de passe d'application. — [Glama ni-c/caldav-mcp](https://glama.ai/mcp/servers/ni-c/caldav-mcp) ; [PyPI calendar-mcp](https://pypi.org/project/calendar-mcp/) ; [PyPI caldav-blade-mcp](https://pypi.org/project/caldav-blade-mcp/)
- **Paperless-ngx MCP** :
  - nloui/paperless-mcp : lister, rechercher, télécharger, téléverser, édition par lots ; stdio ou HTTP.
  - cubinet-code/paperless-ngx-mcp : npm et Docker, HTTP sur POST /mcp.
  - freeformz/paperless-ngx-mcp : Go, plus de 100 outils, REST API v9.
  - baruchiro/paperless-mcp.
  - mcp-paperless-ngx (PyPI) : documents exposés comme ressources.

  Tous demandent l'URL et un token API. En Docker, ne pas utiliser localhost. Aucun serveur officiel. — [Glama paperless-mcp](https://glama.ai/mcp/servers/n9y6rczmxx) ; [pkg.go.dev freeformz](https://pkg.go.dev/github.com/freeformz/paperless-ngx-mcp) ; [PyPI mcp-paperless-ngx](https://pypi.org/project/mcp-paperless-ngx/) ; [Unraid paperless-ngx-mcp](https://ca.unraid.net/apps/paperless-ngx-mcp-08663es03m9xqg)

### Inferences
- Paperless-ngx est le pivot naturel pour les factures belges (PDF Engie, Vivaqua, SWDE, AER), avec un consommateur de boîte mail et des règles par correspondant. Les modes lecture seule des serveurs MCP sont un bon garde-fou.

### Gaps
- Les serveurs MCP mail (IMAP/JMAP) et Google Calendar n'ont pas été recherchés, faute de budget. Leur maintenance n'a pas été vérifiée.

## Q5 — Cadre juridique (RGPD/APD belge, partage d'identifiants, scraping)

### Takeaway
La DSP2 a remplacé le scraping par des interfaces dédiées ; le PSR supprimera l'exemption de fallback. En Belgique, l'autorité de contrôle RGPD est l'**APD** (loi du 3 décembre 2017), et le RGPD est complété par la loi du 30 juillet 2018. Aucune source trouvée sur l'exemption domestique telle que l'APD l'applique.

### Cited Findings
- L'interface dédiée DSP2 « se substitue aux techniques de web scraping » fondées sur les identifiants du client. Depuis le 14 septembre 2019, les banques sans exemption doivent prévoir un mécanisme de secours, et l'UE n'a pas interdit totalement le scraping. — [La finance pour tous, DSP2](https://www.lafinancepourtous.com/decryptages/finance-perso/banque-et-credit/directives-europeennes-sur-les-services-de-paiement/deuxieme-directive-europeenne-sur-les-services-de-paiement-dsp2/) ; [MoneyVox](https://www.moneyvox.fr/banque/actualites/65479/fintech-les-banques-et-europe-limitent-le-web-scraping)
- Le PSR supprime l'exemption de « fallback interface ». — [Hogan Lovells](https://www.hoganlovells.com/en/publications/final-texts-for-psd3-and-psr-awaited-as-european-parliament-and-council-of-eu-announce-provisional)
- L'APD est l'autorité belge de contrôle du RGPD : mesures correctrices et amendes ; créée par la loi du 3 décembre 2017, opérationnelle depuis le 25 mai 2018. Le RGPD est complété par la loi du 30 juillet 2018. La Commission a ouvert en juin 2021 une procédure d'infraction sur son indépendance. — [Legiscope, RGPD Belgique](https://www.legiscope.com/blog/rgpd-belgique-guide.html) ; [Next.ink](https://next.ink/brief-article/rgpd-la-commission-europeenne-ouvre-une-procedure-dinfraction-contre-la-belgique/)

### Inferences
- Pour un traitement purement personnel et auto-hébergé, l'exemption domestique de l'article 2(2)(c) du RGPD s'applique a priori. Elle cesse de couvrir les données de tiers (membres du foyer, correspondants) dès qu'elles sont envoyées à un LLM cloud, qui agit alors comme sous-traitant. Un LLM local, ou une minimisation des données, est préférable.
- Scraper son propre compte avec ses identifiants, ou les confier à un outil tiers, peut violer les CG bancaires et être invoqué comme négligence en cas de fraude. Pas de source belge trouvée.

### Gaps
- Aucune source sur la position de l'APD concernant l'exemption domestique, ni sur la responsabilité en cas de partage d'identifiants bancaires ou itsme en Belgique (loi du 11 mars 2018, Livre VII CDE).
