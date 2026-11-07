# Accès multi-appareils à un assistant IA auto-hébergé (TrueNAS, Claude Agent SDK + MCP) — état au 2026-11-04

Périmètre : rendre un assistant maison joignable depuis le bureau Fedora KDE, un portable, un téléphone Android ou iOS et une montre, en LAN comme à distance. Utilisateur en Belgique (UE), et non en France comme indiqué au départ. Aucun point de ces notes ne dépendait spécifiquement de la France : tout ce qui touche au pays relève du droit de l'UE (RGPD, DMA et web apps iOS dans l'UE) ou de conditions mondiales (WhatsApp), et vaut donc à l'identique en Belgique. Aucune restriction propre à la Belgique n'a été recherchée ni trouvée pour Telegram, Signal, Matrix, Tailscale, Cloudflare ou les apps Claude. Recherche limitée à ~20 appels d'outils ; les points non revérifiés sont signalés.

## Canaux de discussion comme front-end (Telegram, Signal, Matrix, WhatsApp, Discord, e-mail)

### Takeaway
Telegram est le canal le plus simple et le plus riche côté bot (API officielle, webhooks, voix, photos), mais ses bots ne sont jamais chiffrés de bout en bout et les fichiers dépassant 20 Mo exigent un serveur Bot API local. Signal (via signal-cli, non officiel) et Matrix (auto-hébergé, E2EE avec matrix-rust-sdk) sont les options respectueuses de la vie privée, au prix d'une maintenance plus lourde. WhatsApp est à exclure : depuis le 15 janvier 2026, Meta interdit les assistants IA généralistes sur l'API Business.

### Cited Findings
**Telegram**
- Dernière version de la Bot API : 10.3, datée du 24 août 2026 — [Telegram Bot API](https://core.telegram.org/bots/api)
- Webhooks via le serveur cloud limités aux ports 443, 80, 88 et 8443. Un serveur Bot API local accepte n'importe quel port, une IP locale et une URL en HTTP simple. Il télécharge les fichiers sans limite de taille et en envoie jusqu'à 2000 Mo — [Telegram Bot API](https://core.telegram.org/bots/api)
- Bot API cloud : téléchargement (getFile) limité à 20 Mo ; un lien getFile reste valide au moins 1 heure — [GramIO types (doc de TelegramFile)](https://jsr.io/@gramio/types@10.2.0/doc/~/TelegramFile). Envoi par le bot limité à 50 Mo (source secondaire) — [fast.io](https://fast.io/resources/telegram-file-size-limit/). Erreur « file is too big » sur getFile au-delà de la limite — [tdlib/telegram-bot-api #683](https://github.com/tdlib/telegram-bot-api/issues/683)
- La Bot API définit un objet Voice (note vocale : durée, type MIME, taille) et InputMediaVoiceNote (Bot API 10.2) — [Telegram Bot API](https://core.telegram.org/bots/api)

**Signal (signal-cli)**
- Signal ne prend pas signal-cli en charge (« not provided or maintained by us ») — rapporté par [Healthchecks.io blog](https://blog.healthchecks.io/hp-rewrite/4729aced94ebc929baf36eba9b9eca5c)
- Les serveurs de Signal limitent le débit des envois ; Healthchecks.io a contourné le problème en faisant envoyer le premier message par l'utilisateur. C'est l'hypothèse de l'auteur, pas un mécanisme confirmé — [Healthchecks.io blog](https://blog.healthchecks.io/hp-rewrite/4729aced94ebc929baf36eba9b9eca5c)
- signal-cli a ajouté le code de sortie 5 pour les échecs dus au rate limit (0.13.3, avril 2024) et traite les requêtes JSON-RPC en parallèle, donc le client doit s'appuyer sur `id` — [changelog signal-cli (miroir)](https://git.cs.tu-dortmund.de/marvin.weiler/signal-cli-with-http-logging/raw/branch/master/CHANGELOG.md)
- signal-cli-rest-api : en mode JSON-RPC, un rate limit renvoie HTTP 429 avec des challenge tokens. Une ancienne release signalait un problème entre JSON-RPC et appareils liés (#444), sans statut actuel connu — [releases bbernhard/signal-cli-rest-api](https://www.github.com/bbernhard/signal-cli-rest-api/releases)

**Matrix**
- matrix-nio / nio-bot : E2EE par libolm ; le dépôt nio-bot est archivé (lecture seule) depuis le 15 avril 2026, à éviter pour un nouveau projet — [nio-bot GitHub](https://github.com/nexy7574/niobot)
- Pour un bot ou un client Rust, la crate de haut niveau `matrix-sdk` est recommandée ; `matrix-sdk-crypto` sert à ajouter l'E2EE à un client existant — [docs.rs matrix-sdk-crypto](https://docs.rs/matrix-sdk-crypto/)
- L'écosystème passe de libolm à la crypto Rust : node-red-contrib-matrix-chat migre automatiquement l'état libolm au premier démarrage — [node-red-contrib-matrix-chat](https://git.skylar.tech/skylord123/node-red-contrib-matrix-chat/src/tag/v1.0.0-beta.3)

**WhatsApp**
- Les conditions de l'API WhatsApp Business interdisent les assistants IA généralistes : nouveaux comptes dès le 15 octobre 2025, tous les comptes au 15 janvier 2026. ChatGPT, Perplexity, Luzia et Poke ont dû partir. Les cas d'usage métier (support, vente, notifications) restent permis, et Meta décide seule de ce qui est « général » — [TechCrunch](https://techcrunch.com/2025/10/18/whatssapp-changes-its-terms-to-bar-general-purpose-chatbots-from-its-platform/); [respond.io](https://respond.io/blog/whatsapp-general-purpose-chatbots-ban); [Business Standard](https://www.business-standard.com/technology/tech-news/meta-bans-ai-chatbots-from-whatsapp-business-api-chatgpt-to-shut-down-jan-2026-125102200335_1.html)

### Inferences
- Pour des photos de tickets de caisse (quelques Mo), la limite de 20 Mo de la Bot API cloud suffit ; un serveur Bot API local ne devient utile que pour des PDF ou vidéos lourds.
- Telegram : les échanges avec un bot sont des « cloud chats » stockés sur les serveurs de Telegram, et les bots ne peuvent pas ouvrir de « secret chats ». Ceci vient de mes connaissances préalables, non revérifié dans cette session. Conséquence : tout ce qui est envoyé à l'assistant (tickets, données de santé, finances) est lisible par Telegram. Pour un utilisateur en Belgique (UE), c'est surtout une question de confiance envers Telegram, à mettre en regard du RGPD. L'autorité de contrôle belge est l'APD/GBA (non revérifié).
- Signal offre le meilleur chiffrement côté utilisateur, mais le bot dépend d'un outil non officiel, exige un numéro de téléphone dédié ou un appareil lié, et peut casser à chaque changement de protocole de Signal.
- Matrix auto-hébergé sur le NAS garde tout sous contrôle, E2EE compris. Coûts : faire tourner un homeserver (Synapse, Conduit/conduwuit/Tuwunel) et, pour les notifications push, passer par un push gateway (Sygnal ou celui d'Element). Les notifications push n'ont pas été vérifiées dans cette session.
- WhatsApp : un assistant personnel est précisément le cas « généraliste » visé par l'interdiction. Il ne reste que des ponts non officiels (Baileys, whatsmeow, bridge mautrix-whatsapp), qui exposent à un bannissement du compte. À déconseiller.
- Montres (connaissances préalables, non revérifiées) : Telegram et Signal affichent les notifications sur Wear OS et Apple Watch avec réponses rapides ou dictée. Une conversation complète depuis la montre reste limitée.

### Gaps
- Discord (bots, absence d'E2EE, gestion des messages vocaux par les bots) et e-mail (IMAP/SMTP, pièces jointes) : non recherchés faute de budget d'appels. Ce qu'on en sait généralement : Discord n'a pas d'E2EE pour les messages texte ; l'e-mail est universel mais lent et non chiffré par défaut.
- État de Signal en 2026 (nom d'utilisateur et API « bot » officielle éventuelle) : non trouvé.
- Push sur Element X / ntfy / UnifiedPush pour un homeserver auto-hébergé : non vérifié.
- Telegram : formats exacts de sendVoice (OGG/Opus) et règles des secret chats non relus dans la doc.

## Front-ends web/PWA et applications natives ; notifications push des PWA sur Android et iOS

### Takeaway
Open WebUI gère nativement les serveurs MCP en Streamable HTTP depuis la v0.6.31 ; il convient comme front-end web générique, mais il ne fait pas tourner une boucle Agent SDK. Une PWA maison peut recevoir des notifications push sur iOS depuis la 16.4, à condition d'être ajoutée à l'écran d'accueil. Apple a renoncé en mars 2024 à retirer les web apps aux utilisateurs de l'UE.

### Cited Findings
- Open WebUI prend en charge MCP nativement à partir de la v0.6.31, en Streamable HTTP seulement. Les serveurs stdio ou SSE passent par le proxy `mcpo`, qui les traduit en OpenAPI. Prérequis : `WEBUI_SECRET_KEY`. La doc prévient que des changements cassants restent possibles — [Open WebUI docs MCP](https://docs.openwebui.com/features/mcp)
- iOS/iPadOS 16.4 (mars 2023) a introduit le Web Push pour les web apps de l'écran d'accueil, ainsi que la Badging API. Un onglet Safari classique ne peut pas recevoir de push : il faut ajouter l'app à l'écran d'accueil, et la demande de permission exige un geste de l'utilisateur — [OneSignal](https://documentation.onesignal.com/docs/safari-web-push-for-ios); [Pushpad](https://pushpad.xyz/blog/ios-special-requirements-for-web-push-notifications)
- Safari 18.4 a ajouté le Declarative Web Push. iOS 26 ouvre par défaut en mode web app les sites ajoutés à l'écran d'accueil. Il n'y a pas de bannière d'installation automatique — [MagicBell](https://www.magicbell.com/blog/pwa-ios-limitations-safari-support-complete-guide)
- Les sources divergent sur l'installation : certaines disent qu'on peut l'ajouter depuis Chrome ou Edge sur iOS, d'autres seulement via Safari — [OneSignal](https://documentation.onesignal.com/docs/safari-web-push-for-ios) contredit par [webscraft](https://webscraft.org/blog/pwa-pushspovischennya-na-ios-u-2026-scho-realno-pratsyuye?lang=en)
- **Info périmée à signaler :** certaines pages affirment encore qu'en UE les PWA s'ouvrent dans un onglet et ne reçoivent pas de push (iOS 17.4). Or Apple est revenu sur cette décision le 1er mars 2024 : « we will continue to offer the existing Home Screen web apps capability in the EU ». Aucune déclaration d'Apple ne vise explicitement le push — [Engadget](https://www.engadget.com/apple-backtracks-on-plans-to-get-rid-of-web-apps-on-iphones-in-the-eu-195232177.html); [Notificare](https://notificare.com/blog/2024/03/08/apple-reverse-decision-to-remove-pwa/)

### Inferences
- Une PWA maison branchée directement sur le backend Agent SDK garde une seule source de vérité pour la conversation et gère nativement les photos (input `capture`) et la voix (MediaRecorder).
- Le Web Push exige du HTTPS avec un certificat valide. Il passe par les serveurs push d'Apple, Google ou Mozilla, mais le contenu peut être chiffré (RFC 8291). Les certificats `*.ts.net` de Tailscale Serve répondent à l'exigence HTTPS sans rien exposer à Internet. En revanche, le service push doit pouvoir joindre le navigateur, ce qui est le cas via APNs/FCM. Non testé.
- Open WebUI ou LibreChat ne fourniraient qu'une UI de chat sur l'API Anthropic. La mémoire et les outils propres à l'agent Agent SDK seraient contournés, sauf à exposer l'agent comme un endpoint « modèle » compatible OpenAI.

### Gaps
- LibreChat (prise en charge MCP, PWA) : non recherché.
- Support Anthropic natif d'Open WebUI (pipe ou fonction contre endpoint compatible OpenAI) : non vérifié.
- Fiabilité réelle du Web Push sur iOS en 2026 (livraison quand l'app est fermée) : sources marketing uniquement.

## Applications Claude officielles et connecteur MCP distant pointant vers un serveur auto-hébergé

### Takeaway
C'est possible : les custom connectors de claude.ai, Claude Desktop et des apps mobiles acceptent un serveur MCP distant (Streamable HTTP, OAuth ou sans authentification). Mais la connexion part du cloud d'Anthropic, pas de l'appareil de l'utilisateur, donc le serveur doit être joignable publiquement en HTTPS. Un service limité au tailnet ne marche pas. Les « MCP tunnels » (cloudflared) d'Anthropic ne couvrent que l'API et les Managed Agents, pas claude.ai.

### Cited Findings
- Les custom connectors sont disponibles sur les offres Pro, Max, Team et Enterprise ; l'offre Free est limitée à 1 connecteur selon une source tierce. Transports : Streamable HTTP et SSE, SSE étant peut-être déprécié. Serveurs avec ou sans authentification. Callback OAuth : `https://claude.ai/api/mcp/auth_callback`, client name « Claude ». Sans Dynamic Client Registration, on peut saisir un client ID et un secret à la main — [Claude Help Center (via résultats de recherche ; la page renvoie 404 au fetch)](https://support.claude.com/en/articles/11503834-building-custom-connectors-via-remote-mcp-servers); [Boomi](https://help.boomi.com/docs/Atomsphere/Connect/MCPSetup/Connect_claude_setup)
- Mobile : selon l'article d'aide, on utilise sur mobile les connecteurs déjà ajoutés via claude.ai, sans pouvoir en ajouter depuis l'app. Une source tierce affirme le contraire et dit que le mobile n'accepte que l'OAuth, pas les bearer tokens — [Claude Help Center](https://support.claude.com/en/articles/11503834-building-custom-connectors-via-remote-mcp-servers); contredit par [Poodll](https://support.poodll.com/support/solutions/articles/19000180262)
- Le serveur doit être joignable publiquement en HTTPS. Les serveurs derrière un VPN ou sur un réseau privé échouent sur tous les clients, y compris Claude Desktop placé dans ce réseau, car la connexion vient du cloud d'Anthropic. Le MCP local (STDIO) ne fonctionne que dans Claude Desktop — [mer.vin, août 2026 (secondaire)](https://mer.vin/2026/08/local-vs-remote-mcp-how-claude-custom-connectors-work/); [Boomi](https://help.boomi.com/docs/Atomsphere/Connect/MCPSetup/Connect_claude_setup)
- IP sortantes officielles d'Anthropic pour les appels MCP : `160.79.104.0/21` et `153.61.208.0/20` (IPv4). Les anciennes IP `34.162.x.x` sont retirées — [Anthropic IP addresses](https://platform.claude.com/docs/en/api/ip-addresses). Note : plusieurs sources tierces ne citent que `160.79.104.0/21`, alors que la page officielle donne aussi `153.61.208.0/20`.
- Un utilisateur rapporte que son connecteur n'a fonctionné qu'après ouverture complète à Internet, malgré l'allowlist `160.79.104.0/21`. Signalement non confirmé — [anthropics/claude-ai-mcp #422](https://github.com/anthropics/claude-ai-mcp/issues/422)
- MCP tunnels (research preview) : `cloudflared` sortant seulement, plus un proxy Anthropic, triple couche (mTLS externe, TLS interne dont Cloudflare n'a pas la clé, OAuth sur chaque serveur MCP). Doc officielle : « MCP tunnels created through the Console are not available as connectors in claude.ai ». Réservés aux Managed Agents et à la Messages API ; non éligibles au ZDR — [Anthropic MCP tunnels](https://platform.claude.com/docs/en/agents-and-tools/mcp-tunnels/overview)
- Tailscale Funnel peut servir à cette exposition publique : ports 443, 8443 ou 10000 seulement, bande passante limitée et non configurable, Funnel en bêta. TLS terminé sur l'appareil, les relais ne déchiffrent pas — [Tailscale Funnel KB](https://tailscale.com/kb/1223/funnel)

### Inferences
- Pour Sophia, le connecteur claude.ai donnerait les apps Claude officielles (desktop, mobile, voix de l'app Claude) comme front-end gratuit, sur l'abonnement plutôt que sur l'API. Revers : le cerveau est alors claude.ai et non l'agent Agent SDK maison. La mémoire et la boucle d'agent locales ne sont pas utilisées ; seuls les outils MCP le sont.
- Une exposition publique impose un OAuth 2.1 correct sur le serveur MCP. On peut ajouter une allowlist des IP Anthropic (Funnel ne filtre pas par IP ; Cloudflare Tunnel + WAF le permet). Cloudflare Access en mode navigateur ne convient pas, car le client est un serveur d'Anthropic. Il faudrait un service token, que les connecteurs claude.ai ne savent probablement pas envoyer (non vérifié).
- Le serveur MCP exposé doit être restreint à des outils peu dangereux, ou en lecture seule, car il devient une surface d'attaque publique.

### Gaps
- La page officielle du Help Center renvoie 404 au fetch : le contenu exact (CIMD, prise en charge des bearer tokens statiques en 2026) n'a pas été vérifié directement.
- Je n'ai pas trouvé si une future version des MCP tunnels couvrira claude.ai.

## Voix : pipeline Home Assistant Assist, Wyoming, STT/TTS locaux, voix sur la montre

### Takeaway
Home Assistant Assist est la voie la plus mûre pour la voix, y compris sur montre Wear OS : Assist peut devenir l'assistant par défaut de la montre, déclenché par la couronne. Son agent conversationnel peut être Claude (intégration Anthropic) enrichi d'outils MCP, ce qui permet de brancher Sophia comme serveur MCP derrière Assist.

### Cited Findings
- Wear OS : Assist arrive avec l'app Companion de Home Assistant, sous forme de tuile ou de complication. Il peut devenir l'assistant numérique par défaut (appui sur la couronne ou le bouton). La doc a été rédigée pour Wear OS 4.0 — [HA docs Assist on Android](https://home-assistant.io/voice_control/android/)
- Pas de wake word natif sur Wear OS (demande communautaire, 2024) — [HA community](https://community.home-assistant.io/t/assist-on-wear-os-without-tick-send-buttons/778297)
- La qualité de la saisie vocale sur montre dépend du speech-to-text de la montre (retour communautaire sur une Amazfit) — [HA community](https://community.home-assistant.io/t/ha-voice-i-turned-my-amazfit-smartwatch-into-a-voice-remote-for-home-assistant/1019542)
- Piper (TTS local) : 23 langues et plus de 70 voix en 2023 (chiffre ancien) — [HA blog 2023](https://home-assistant.io/blog/2023/07/20/year-of-the-voice-chapter-3)
- L'intégration MCP de Home Assistant fait de HA un client MCP en SSE, avec les outils seulement (ni prompts, ni ressources, ni sampling). Elle ajoute des outils aux agents conversationnels, dont celui d'Anthropic. HA peut aussi exposer son API Assist comme serveur MCP, filtrée par les entités exposées — [HA MCP integration docs (miroir)](https://git.sebastienjean.net/jeans/home-assistant.io/raw/branch/rc/source/_integrations/mcp.markdown)
- Un agent conversationnel ne pouvait choisir que le contrôle de HA ou un seul serveur MCP, pas plusieurs à la fois (demande communautaire, état 2026 non confirmé) — [HA community](https://community.home-assistant.io/t/allow-assist-and-multiple-mcp-servers-for-a-conversation-agent/871869)

### Inferences
- Architecture possible : téléphone ou montre → app HA Companion (Assist) → STT (Whisper/faster-whisper via Wyoming, ou cloud) → agent conversationnel → TTS Piper. L'agent est soit l'intégration Anthropic avec Sophia en MCP, soit un agent personnalisé qui appelle le backend Sophia. HA gère alors le transport mobile (app Companion et accès distant), ce qui hérite de son modèle d'accès : Tailscale, ou Nabu Casa payant.
- Si HA n'est qu'un client SSE, le serveur MCP de Sophia doit aussi parler SSE, ou passer par un adaptateur.
- Apple Watch : rien de vérifié pour Assist. Côté iOS, le raccourci Siri vers l'app HA est la piste habituelle, à vérifier.

### Gaps
- Docs officielles Wyoming / Whisper / faster-whisper, qualité du STT français, performance CPU sur le NAS : non recherché faute de budget d'appels.
- Assist sur Apple Watch en 2026 : non trouvé.
- Changements de 2026 sur l'intégration MCP de HA (Streamable HTTP, multi-serveurs) : non confirmé.

## Accès distant sécurisé : Tailscale, WireGuard, Cloudflare Tunnel + Access, authentification, risques d'exposition

### Takeaway
Par défaut, rester dans le tailnet : Tailscale Serve, avec HTTPS `*.ts.net` et ACL/grants. N'exposer publiquement (Funnel ou Cloudflare Tunnel) que le strict nécessaire, par exemple un serveur MCP en OAuth pour claude.ai ou un webhook Telegram. Le cas OpenClaw montre ce que coûte un panneau d'agent IA exposé sur Internet.

### Cited Findings
- Tailscale Serve partage un service uniquement avec les appareils du tailnet ; Funnel l'expose à tout Internet, à quiconque connaît l'URL. Un même port ne peut pas être Serve et Funnel à la fois : la dernière commande l'emporte. Funnel demande Tailscale ≥ 1.38.3, MagicDNS, HTTPS et l'attribut de nœud `funnel` dans la policy (par défaut `autogroup:member`). Les ports sont limités à 443, 8443 et 10000 — [Tailscale Funnel KB](https://tailscale.com/kb/1223/funnel); [tailscale funnel CLI](https://tailscale.com/kb/1311/tailscale-funnel)
- La syntaxe des commandes Serve et Funnel a changé en 1.52 : les vieux tutoriels sont périmés — [tailscale funnel CLI](https://tailscale.com/kb/1311/tailscale-funnel)
- OpenClaw : CVE-2026-25253, publiée le 3 février 2026. Une faille de validation d'origine WebSocket permet une RCE en un clic. SecurityScorecard a compté d'abord 28 663 IP, puis plus de 135 000 instances exposées, dont plus de 15 000 vulnérables à la RCE. Bitsight en compte plus de 30 000 au 8 février. Les chiffres varient fortement selon la source et la date (63 070 instances vivantes fin mars d'après Censys ; un « watchboard » en annonce plus de 250 000) — [The Register](https://www.theregister.com/2026/02/09/openclaw_instances_exposed_vibe_code/); [SiliconANGLE](https://siliconangle.com/?p=730316); [clawdocs known vulnerabilities](https://clawdocs.org/security/known-vulnerabilities). Le chiffre « 93 % avec contournement d'authentification » vient d'un seul blog DEV et n'est pas vérifié — [DEV Community](https://dev.to/tiamatenity/openclaw-has-42000-exposed-instances-and-a-cvss-88-rce-heres-what-you-need-to-know-4nh4)
- Anthropic recommande, pour les serveurs MCP privés, les MCP tunnels (sortants seulement, sans port entrant) ou l'allowlist IP. Valable pour l'API et les Managed Agents seulement — [Anthropic MCP tunnels](https://platform.claude.com/docs/en/agents-and-tools/mcp-tunnels/overview)

### Inferences
- Schéma recommandé pour Sophia :
  - Tous les appareils de l'utilisateur sont dans le tailnet (Fedora, portable, Android, iOS, et Wear OS si le client Tailscale y est disponible, à vérifier).
  - La PWA ou l'API de Sophia est servie par `tailscale serve` en HTTPS.
  - Une ACL/grant limite l'accès à l'utilisateur et à ses appareils taggés.
  - Aucun port n'est ouvert sur la box.
- Les canaux de messagerie (Telegram, Signal, Matrix) n'exigent aucune exposition entrante s'ils fonctionnent en mode sortant : long polling `getUpdates` pour Telegram, daemon signal-cli, sync Matrix. C'est un avantage de sécurité majeur sur les webhooks.
- Authentification multicanal : faire une allowlist stricte des identifiants (chat_id Telegram, numéro ou UUID Signal, MXID Matrix, identité Tailscale via les en-têtes `Tailscale-User-Login` de Serve). Il faut refuser tout autre expéditeur, car un bot Telegram est trouvable par n'importe qui.
- WireGuard brut est équivalent côté sécurité, mais il faut ouvrir un port UDP sur la box et gérer les clés soi-même. Tailscale le fait à sa place, avec un traversal NAT (connaissances préalables).
- Cloudflare Tunnel + Access : bon pour une exposition web authentifiée (SSO, OTP e-mail). Mais Cloudflare termine le TLS et voit le contenu, au contraire de Funnel. Non revérifié dans la doc Cloudflare pendant cette session.

### Gaps
- Docs Tailscale ACL/grants et app Wear OS de Tailscale : non relues.
- Doc officielle Cloudflare Access (service tokens, terminaison TLS) : non fetchée.

## Continuité multicanal d'une même conversation ou mémoire (OpenClaw, Home Assistant, Khoj)

### Takeaway
OpenClaw est le modèle le plus explicite. Une clé de session détermine le regroupement : par défaut, tous les messages directs partagent une session « main », quel que soit le canal. Avec un scope par pair, des `identityLinks` relient les identifiants Telegram, WhatsApp, etc. à une identité canonique. Khoj annonce de nombreux clients, sans documentation claire sur la mémoire partagée.

### Cited Findings
- OpenClaw `session.dmScope` :
  - `main` (par défaut) : tous les messages directs partagent la session principale, pour la continuité ;
  - `per-peer` : isolation par expéditeur, tous canaux confondus ;
  - `per-channel-peer` et `per-account-channel-peer` : variantes plus fines.

  — [OpenClaw docs session](https://docs.openclaw.ai/concepts/session/index.html)
- `session.identityLinks` associe des identifiants préfixés par fournisseur (`telegram:123…`, `whatsapp:+33…`) à une identité canonique. La clé de session devient `agent:<agentId>:direct:<nom>`. C'est inutile en mode `main`, puisque tout y est déjà partagé — [OpenClaw docs session](https://docs.openclaw.ai/concepts/session/index.html); [it-huset guide](https://it-huset.github.io/openclaw-guide/docs/sessions)
- Divergences relevées : une source dit que l'onboarding CLI écrit `per-channel-peer` par défaut ; le format de `identityLinks` diffère selon les sources. Une erreur dans les liens peut injecter l'historique d'un utilisateur dans le contexte d'un autre — [yeasy OpenClaw guide (zh)](https://yeasy.gitbook.io/openclaw_guide/di-er-bu-fen-jin-jie-shi-yong/06_context_memory/6.1_sessions); [eastondev (de)](https://eastondev.com/blog/de/posts/ai/20260205-openclaw-multi-channel-config/)
- Khoj : open source et auto-hébergeable, accessible depuis le navigateur, Obsidian, Emacs, le bureau, le téléphone et WhatsApp, avec des automatisations livrées par e-mail. Aucune source officielle ne décrit la synchronisation de la mémoire entre clients — [khoj-ai/khoj](https://github.com/khoj-ai/khoj)
- Home Assistant : les agents conversationnels LLM (dont Anthropic) sont branchés au pipeline Assist ; pas de données trouvées sur la persistance d'une conversation entre appareils — [Hermify](https://www.hermify.io/en/blog/ai-agent-home-assistant-integration)

### Inferences
- Pour Sophia, mono-utilisateur, la solution la plus simple est le modèle `main` d'OpenClaw : une seule conversation et une seule mémoire côté serveur, quel que soit le canal d'entrée (PWA, Telegram, Assist, connecteur MCP). Chaque adaptateur de canal authentifie l'expéditeur par allowlist, puis l'associe à l'unique identité.
- La continuité suppose que l'état (historique, mémoire longue) vit sur le NAS et non dans le client. Les apps Claude officielles cassent ce modèle : leur historique reste chez claude.ai. Seuls les outils MCP, par exemple un outil « mémoire », peuvent faire le pont.
- Il faut décider comment répondre selon le canal (voix courte pour la montre, texte riche pour la PWA), par exemple avec un champ « canal » dans le contexte de chaque message.

### Gaps
- Khoj : mécanisme exact de l'historique partagé entre clients non documenté dans les sources trouvées.
- Home Assistant : durée et portée du `conversation_id` d'Assist entre appareils non vérifiées.
