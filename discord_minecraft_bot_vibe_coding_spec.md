# Discord Voice-Triggered Minecraft Server Bot

## Product Requirements, Technical Architecture, Implementation Plan, and Vibe-Coding Specification

**Document purpose:** A complete implementation brief for an AI coding
assistant (VS Code Copilot, Cursor, Claude Code, etc.).\
**Project type:** Python Discord bot + Minecraft server orchestration on
Android/Termux (with Docker as an optional Linux deployment).\
**MVP target:** One persistent shared Minecraft Java server, triggered
by the first person entering a configured Discord voice channel.

------------------------------------------------------------------------

# 1. Project overview

Build a Discord bot that monitors one administrator-configured voice
channel. When the first human user enters that channel while it is
empty, the bot posts an interactive message in a configured text channel
asking whether the group wants to start its Minecraft server.

If a user accepts, the bot creates or starts the group's shared
Minecraft server on the owner's Android/Termux host, waits until Minecraft
is ready, verifies that the public network endpoint is available, and
posts the connection address in Discord.

When the last human leaves the monitored voice channel, the bot starts a
15-minute shutdown countdown. If someone rejoins before the countdown
expires, the countdown is cancelled. If the channel remains empty for
the full 15 minutes, the bot gracefully stops the Minecraft server while
preserving the world. The next session starts the same world again.

The bot must not require users to run terminal commands or know the
server's internal IP address.

## 1.1 Product goals

1.  Make starting a shared Minecraft session as easy as joining a
    Discord voice channel and clicking a button.
2.  Host Minecraft inside Termux on the owner's Android device to avoid
    paying for a continuously running game-hosting service.
3.  Preserve the same Minecraft world and player progress between
    sessions.
4.  Avoid duplicate server creation and unsafe concurrent operations.
5.  Make the system recover safely after bot restarts, device restarts,
    Java/server-process failures, or Discord reconnects.
6.  Keep Discord interaction, Minecraft lifecycle management,
    networking, and persistence cleanly separated.

## 1.2 Non-goals for the MVP

-   Multiple independent Minecraft worlds or servers.
-   Automatic cloud VM provisioning.
-   Bedrock hosting or Java/Bedrock cross-play.
-   A web dashboard.
-   Public multi-tenant hosting.
-   Arbitrary Docker command execution from Discord.
-   Automatically deleting worlds or player data.
-   Audio recording or joining/listening to voice conversations.

Design the code so these features could be added later, but do not
implement them before the MVP works reliably.

------------------------------------------------------------------------

# 2. Confirmed product decisions

These are requirements, not open questions.

  -----------------------------------------------------------------------
  Area                                Decision
  ----------------------------------- -----------------------------------
  Trigger                             First human user joins an empty,
                                      configured voice channel

  Group model                         One shared Minecraft server for the
                                      group

  Prompt                              Interactive Discord message with
                                      Create Server and Not Now buttons

  Server creation                     On demand

  Hosting                             Android/Termux by default; Docker
                                      is an optional Linux deployment

  Initial edition                     Minecraft Java Edition

  Initial server software             Paper or Purpur, selected with a
                                      tested Java-compatible build

  Server runtime                      Termux-native Java process
                                      (Docker optional on Linux)

  Public connectivity                 Playit.gg tunnel initially, with a
                                      provider abstraction

  Persistence                         SQLite database and persistent
                                      world directory

  Shutdown                            15 minutes after the monitored
                                      voice channel becomes empty

  Rejoin behaviour                    Cancel pending shutdown if a human
                                      returns

  World lifecycle                     Preserve world; stop Java process or
                                      container; never delete it during normal
                                      shutdown

  Deployment                          Termux/termux-services; optional
                                      systemd on Linux

  Main language                       Python

  Discord library                     discord.py 2.x
  
  TLauncher compatibility             Offline/cracked-mode authentication
                                      enabled explicitly and constrained
                                      by allowlist/whitelist
  -----------------------------------------------------------------------

## 2.2 Termux and TLauncher compatibility

-   **Termux is the primary MVP host.** The application and Minecraft
    server must run as normal Termux user processes; root and a privileged
    container runtime are not requirements.
-   Do not assume Docker works in Termux. Docker must be an adapter for
    Linux hosts, not a dependency of the core lifecycle implementation.
-   The server process must be manageable from Termux with an allowlisted
    Java command, bounded process lifecycle, and logs stored on shared
    storage only if Android permissions and the chosen Termux setup allow
    it.
-   TLauncher itself is only a client launcher. Compatibility is achieved
    by a Minecraft Java server mode that accepts offline usernames.
-   Set `server.properties` `online-mode=false` only after the server owner
    explicitly enables `OFFLINE_MODE=true` or `TLAUNCHER_COMPATIBLE=true`.
    The setting must never be silently or implicitly enabled.
-   An offline-mode server is not able to verify Mojang/Microsoft identities
    and is vulnerable to username impersonation. Whitelisting is strongly
    recommended for public servers. If an owner explicitly disables it, warn
    that anyone can join and impersonate arbitrary usernames.
-   `online-mode=true` remains the secure default for official Microsoft
    accounts. TLauncher users may require offline mode and must follow the
    explicitly documented security trade-off.
-   UUID-based player data can change across authentication modes. Never
    switch `online-mode` on an existing world casually; document and test a
    migration/backup before changing it.
-   The bot must verify actual login behavior with the selected Minecraft
    version and chosen authentication mode. Do not claim TLauncher
    compatibility solely by setting `online-mode=false`.

## 2.1 Important trigger semantics

-   Only the configured voice channel is monitored.
-   A trigger occurs on a transition from zero human members to at least
    one human member.
-   Bots must not count as human participants.
-   If the bot itself joins a voice channel, that must not trigger the
    workflow.
-   Additional users joining an already occupied channel do not create
    another prompt.
-   A user leaving and rejoining while other humans remain in the
    channel does not create a new prompt.
-   If the channel becomes empty and later someone joins again, that is
    a new voice session.
-   The bot must reconcile actual channel membership after reconnecting
    to Discord; it must not assume in-memory event history is complete.

------------------------------------------------------------------------

# 3. User journeys and Discord experience

## 3.1 First person joins

1.  A human joins the configured Minecraft voice lobby.
2.  The bot detects that the channel was previously empty.
3.  The bot checks current persisted server state and Java/Docker process state.
4.  If the server is online, it posts the existing server details.
5.  If the server is stopped, it posts a prompt offering to start it.
6.  If no server exists yet, it posts a prompt offering to create it.
7.  If creation or startup is already in progress, it posts the current
    progress/status rather than starting another operation.

Suggested prompt:

> **Minecraft Server**
>
> Someone has joined the Minecraft lobby. Would you like to start the
> shared Minecraft server for everyone in this voice channel?
>
> \[Create / Start Server\] \[Not Now\]

The button label should reflect the current server state: "Create
Server" for a first-time setup and "Start Server" when a saved world
already exists.

## 3.2 Multiple people join

Example: - Alice joins an empty channel: one prompt is posted. - Bob
joins: no second prompt. - Charlie joins: no second prompt. - Alice
clicks Create Server: exactly one creation/start operation begins. - Bob
and Charlie can see the progress and final connection details.

The first successful button interaction wins. Other clicks receive an
ephemeral response explaining that the request is already being handled.

## 3.3 Creation and startup progress

The bot should update the same Discord message where practical. Do not
spam a new message for every log line.

Suggested progress stages: 1. Request accepted. 2. Checking device
resources. 3. Preparing persistent world directory. 4. Creating or starting
the Minecraft Java process or container. 5. Waiting for Minecraft readiness.
6. Checking public tunnel. 7. Server ready.

Do not claim the server is ready merely because the Java process or
Docker container exists. Minecraft must pass a real readiness check and the public
endpoint must be available before the bot publishes a usable address.

## 3.4 Ready message

The final Discord embed should show: - Online status. - Public hostname
and port. - Minecraft edition and version. - Maximum player count. -
Current player count, if reliably available. - A copyable address in a
code block. - A timestamp or session identifier. - Optional
Start/Stop/Status controls according to permissions.

Example:

> **Minecraft server is ready**
>
> Address: `example.playit.gg:12345`
>
> Edition: Java\
> Software: Paper\
> Status: Online\
> Players: 0/10
>
> Join using the address above. The world is persistent and will be
> saved when the server stops.

Use the actual tunnel hostname and port returned by the configured
networking provider. Never hardcode the example address.

## 3.5 Everyone leaves

1.  Detect that the last human has left the configured voice channel.
2.  Record an absolute shutdown deadline: current UTC time + 900
    seconds.
3.  Set the server/session state to `SHUTDOWN_PENDING`.
4.  Post a notice showing the 15-minute countdown.
5.  If a human rejoins, cancel the pending countdown and restore
    `ONLINE` state.
6.  If the deadline expires and the channel is still empty, gracefully
    stop Minecraft.
7.  Verify the container has stopped.
8.  Record the stopped state and preserve the world directory.
9.  Notify Discord that the server is offline and the world has been
    saved.

The timer must be based on a persisted deadline, not only an in-memory
`asyncio.sleep(900)` task.

------------------------------------------------------------------------

# 4. Architecture

## 4.1 High-level components

``` text
Discord Guild
  |
  +-- Configured Voice Channel
  |      |
  |      +-- Discord voice-state events
  |
  +-- Configured Text Channel
         |
         +-- Prompt / progress / ready / shutdown messages
         +-- Buttons and slash commands
                  |
                  v
          Discord Bot (discord.py)
                  |
          Application / Use Cases
                  |
        +---------+-----------+
        |         |           |
        v         v           v
  Session      Server      Notification
  Manager      Manager       Service
        |         |
        |         +--------------------+
        |                              |
        v                              v
     SQLite                    Infrastructure adapters
                                   |
                         +---------+----------+
                         |                    |
                         v                    v
               Server Process Manager   Network Provider
                         |                    |
                         v                    v
                 Termux Java process      Playit or port forwarding
                         |
                         v
                  Persistent world data
```

The primary adapter starts and stops a Java process directly in Termux.
An optional `DockerServerManager` may implement the same server-manager
interface on a conventional Linux host. The application/core code must not
contain Termux-specific or Docker-specific process commands.

## 4.2 Architectural boundaries

### Discord adapter

Responsible for: - Discord client setup. - Voice-state event handling. -
Slash commands. - Buttons and persistent views. - Embeds and user-facing
messages. - Discord permission checks.

It must not contain Docker commands or direct SQL queries.

### Application/core layer

Responsible for: - Session orchestration. - Server lifecycle state
transitions. - Creation/start/stop use cases. - Concurrency control. -
Shutdown scheduling. - Readiness orchestration. - Recovery after
restarts.

It should depend on interfaces/protocols rather than Discord-specific or
Docker-specific classes wherever practical.

### Infrastructure layer

Responsible for: - Termux Java process management and the optional Docker
adapter. - SQLite repositories. - Minecraft server configuration. -
Network-provider integration. - Android/Termux resource and battery checks.

### Domain/models layer

Responsible for: - Server and session models. - Enumerated lifecycle
states. - Valid state transitions. - Configuration validation.

------------------------------------------------------------------------

# 5. Recommended project structure

Use a modular structure. Do not put the entire bot into one `bot.py`
file.

``` text
minecraft-discord-bot/
├── bot.py
├── config.py
├── requirements.txt
├── pyproject.toml
├── .env.example
├── .gitignore
├── README.md
│
├── app/
│   ├── __init__.py
│   ├── bootstrap.py
│   ├── container.py
│   └── lifespan.py
│
├── bot/
│   ├── __init__.py
│   ├── client.py
│   ├── events/
│   │   ├── __init__.py
│   │   └── voice_events.py
│   ├── commands/
│   │   ├── __init__.py
│   │   ├── minecraft.py
│   │   └── admin.py
│   ├── views/
│   │   ├── __init__.py
│   │   ├── creation_view.py
│   │   └── server_controls_view.py
│   └── embeds/
│       ├── __init__.py
│       └── server_embeds.py
│
├── core/
│   ├── __init__.py
│   ├── server_manager.py
│   ├── session_manager.py
│   ├── lifecycle_manager.py
│   ├── shutdown_scheduler.py
│   ├── readiness_checker.py
│   ├── recovery_manager.py
│   ├── resource_checker.py
│   └── exceptions.py
│
├── domain/
│   ├── __init__.py
│   ├── models.py
│   ├── enums.py
│   ├── state_machine.py
│   └── protocols.py
│
├── infrastructure/
│   ├── __init__.py
│   ├── termux_server_manager.py
│   ├── docker_manager.py
│   ├── database.py
│   ├── repositories/
│   │   ├── __init__.py
│   │   ├── server_repository.py
│   │   ├── session_repository.py
│   │   └── settings_repository.py
│   ├── networking/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   └── playit_provider.py
│   ├── minecraft/
│   │   ├── __init__.py
│   │   ├── config_generator.py
│   │   └── rcon_client.py
│   └── logging_config.py
│
├── database/
│   ├── schema.sql
│   └── migrations/
│
├── minecraft/
│   └── worlds/
│       └── .gitkeep
│
├── scripts/
│   ├── install_termux.sh
│   ├── start_termux.sh
│   ├── stop_termux.sh
│   ├── backup_world.sh
│   └── restore_world.sh
│
├── deploy/
│   ├── termux/
│   │   └── README.md
│   └── linux/
│       ├── minecraft-discord-bot.service
│       └── docker/
│
├── tests/
│   ├── unit/
│   │   ├── test_state_machine.py
│   │   ├── test_session_manager.py
│   │   ├── test_shutdown_scheduler.py
│   │   └── test_server_manager.py
│   ├── integration/
│   │   ├── test_docker_manager.py
│   │   └── test_database.py
│   └── fakes/
│       ├── fake_docker.py
│       └── fake_network_provider.py
│
├── data/
│   └── .gitkeep
├── backups/
│   └── .gitkeep
└── logs/
    └── .gitkeep
```

Keep secrets, database files, worlds, logs, and backups out of Git.

------------------------------------------------------------------------

# 6. Server lifecycle and state machine

Use explicit states. Avoid scattered booleans such as `is_running`,
`is_creating`, and `is_stopping` that can contradict each other.

Recommended states:

  -----------------------------------------------------------------------
  State                               Meaning
  ----------------------------------- -----------------------------------
  `IDLE`                              No active Discord session; server
                                      may not exist

  `PROMPT_PENDING`                    Creation/start prompt is awaiting a
                                      decision

  `CREATING`                          First-time server/container setup
                                      is running

  `STARTING`                          Existing or new Minecraft server is
                                      starting

  `ONLINE`                            Minecraft is ready and public
                                      endpoint is verified

  `SHUTDOWN_PENDING`                  Voice channel is empty; 15-minute
                                      deadline active

  `STOPPING`                          Graceful stop is in progress

  `STOPPED`                           Container is stopped; world data is
                                      retained

  `ERROR`                             An operation failed and needs
                                      recovery or administrator action
  -----------------------------------------------------------------------

Expected transitions:

``` text
IDLE -> PROMPT_PENDING
PROMPT_PENDING -> CREATING
PROMPT_PENDING -> STARTING
PROMPT_PENDING -> IDLE              (Not Now / prompt expires)
CREATING -> STARTING
STARTING -> ONLINE
ONLINE -> SHUTDOWN_PENDING
SHUTDOWN_PENDING -> ONLINE          (human rejoins)
SHUTDOWN_PENDING -> STOPPING        (deadline expires)
STOPPING -> STOPPED
STOPPED -> PROMPT_PENDING           (next voice session)
Any operational state -> ERROR      (unrecoverable operation failure)
ERROR -> STARTING / STOPPED         (after explicit or automatic recovery)
```

Implement allowed transitions centrally in `domain/state_machine.py`.
Reject invalid transitions and log them.

## 6.1 Concurrency and idempotency

This is a critical requirement.

-   Use an `asyncio.Lock` for in-process server lifecycle operations.
-   Use a database transaction or compare-and-set update to claim a
    creation operation.
-   Add a unique constraint so only one active shared server can exist
    for the configured guild/group.
-   Use deterministic container labels, for example
    `managed-by=discord-minecraft-bot` and `guild-id=<id>`.
-   Before creating a container, search for the expected existing
    container by labels/name and reconcile it.
-   Treat repeated button clicks as idempotent: they must return the
    existing operation/result rather than create another server.
-   Do not allow an old shutdown task to stop a server after a rejoin.
    Use a persisted `shutdown_generation` integer or session token. A
    task must check that its generation still matches the database
    before stopping.
-   Do not hold a database transaction open while waiting several
    minutes for Java/Docker or Minecraft. Claim the operation in a short
    transaction, perform external work, then persist each result.

For a single bot process, an `asyncio.Lock` plus SQLite transactional
claims is adequate. If multiple bot processes are ever deployed, add a
proper cross-process lease/lock strategy.

------------------------------------------------------------------------

# 7. Voice-channel event handling

Use `discord.py`'s `on_voice_state_update(member, before, after)` event
and enable the `GUILD_VOICE_STATES` intent.

Pseudocode:

``` python
async def on_voice_state_update(member, before, after):
    if member.bot:
        return

    monitored_id = settings.voice_channel_id

    joined_monitored = (
        after.channel is not None
        and after.channel.id == monitored_id
        and (before.channel is None or before.channel.id != monitored_id)
    )

    left_monitored = (
        before.channel is not None
        and before.channel.id == monitored_id
        and (after.channel is None or after.channel.id != monitored_id)
    )

    if joined_monitored:
        await session_manager.handle_member_join(member.guild.id)

    if left_monitored:
        await session_manager.handle_member_leave(member.guild.id)
```

Important implementation detail: event order and cached voice-state
membership can be briefly inconsistent. The handler should
fetch/reconcile the current channel member list when necessary, count
only non-bot members, and serialize transitions per guild/session.

The event handler should not directly start Java processes or Docker containers. It
should call a use case in `session_manager.py`.

## 7.1 Session semantics

A Discord voice session begins when the monitored channel changes from
empty to occupied and ends when it becomes empty.

The Minecraft world is persistent across sessions. The Discord session
is not the Minecraft world itself.

Store: - Guild ID. - Voice channel ID. - Notification channel ID. -
Session start/end. - Session status. - Associated server ID. - Prompt
message ID. - Status/ready message ID. - Shutdown deadline. - Shutdown
generation.

If a new voice session begins while the Minecraft server is already
online, post the existing server details. Do not create a second server.

------------------------------------------------------------------------

# 8. Discord interface and permissions

## 8.1 Required buttons

### Creation prompt

-   `Create / Start Server`
-   `Not Now`

### Server status message

Optional controls: - `Copy Address` (or display address in a
copy-friendly code block; Discord buttons cannot directly copy text to a
user's clipboard). - `Refresh Status` - `Stop Server` (admin/authorized
role only).

Do not promise a true clipboard-copy action from a Discord button;
Discord bots cannot write to a user's clipboard. Display the address
clearly so users can copy it manually.

## 8.2 Button security

-   Validate guild ID, channel ID, and session ID on every interaction.
-   Validate that the interaction is from an allowed guild.
-   Use role-based authorization for destructive operations.
-   Decide whether any voice-channel participant can accept the creation
    prompt. MVP recommendation: any non-bot participant currently in the
    monitored voice channel can accept.
-   Only configured administrators/roles can stop the server manually,
    change settings, or run backups.
-   Expire old prompt buttons and handle expired interactions
    gracefully.
-   Use persistent Discord views if buttons must continue working after
    bot restart. Persist message IDs and re-register views during
    startup.
-   Never trust a button's custom ID alone as authorization; re-check
    the database and Discord state.

## 8.3 Slash commands

Implement: - `/minecraft status` --- everyone. - `/minecraft address`
--- everyone when endpoint is available. - `/minecraft start` ---
authorized participants/admins. - `/minecraft stop` --- administrator
role only. - `/minecraft restart` --- administrator role only. -
`/minecraft backup` --- administrator role only. - `/minecraft setup`
--- administrator only; configure voice/text channels. -
`/minecraft settings` --- administrator only. - `/minecraft logs` ---
administrator only, return a safe, truncated diagnostic summary (never
secrets).

Slash commands supplement the automatic voice workflow; they do not
replace it.

------------------------------------------------------------------------

# 9. Minecraft server management

## 9.1 Termux-native server (primary)

Use a direct Java process in Termux for the MVP. The process must run
without Docker, `sudo`, or a privileged Linux user.

Recommended layout:

``` text
$HOME/minecraft-discord/
├── app/
├── data/
│   ├── bot.db
│   └── server/
├── java/
├── backups/
├── logs/
└── config/
```

The implementation must:

-   Install a verified ARM64-compatible Java runtime from Termux packages
    or an implementation explicitly supporting Android/aarch64.
-   Download or build a pinned Paper/Purpur server jar for a validated
    Minecraft version.
-   Start exactly one server process with an allowlisted Java command.
-   Use a fixed working directory and persistent world directory.
-   Set a safe heap limit based on measured Android memory; do not rely
    on host memory assumptions.
-   Send console commands through a bounded stdin/RCON interface.
-   Track PID, process state, exit code, startup log, and graceful stop
    result.
-   Capture a bounded log tail and rotate logs.
-   Stop cleanly on Android/Termux service shutdown where practical.
-   Configure `server.properties` through validation and preserve unrelated
    existing properties for an existing world.
-   Configure `EULA=true` only after explicit administrator acceptance.
-   Set `online-mode=true` by default. Set `online-mode=false` only for an
    explicit TLauncher-compatible configuration.
-   For public offline-mode servers, recommend `white-list=true` and an
    allowlist of trusted usernames. If the owner explicitly requests
    unrestricted access, warn that usernames are not authenticated and anyone
    may impersonate arbitrary names.

Termux behavior changes outside the application's control may suspend the
process, terminate it, or disconnect networking. The README must document
acquiring a Termux wake lock and battery/unrestricted-app settings. The
bot must reconcile process state after reconnecting.

## 9.2 Optional Docker deployment

Docker remains an optional deployment adapter for an ordinary Linux host.
Do not require Docker for Termux. Where Docker is used:

-   Use the community-maintained `itzg/minecraft-server` image.
-   Pin a tested image tag or digest; do not use `latest`.
-   Mount persistent world data, apply memory and CPU limits, and avoid
    privileged mode.
-   Never mount the Docker socket into the Minecraft container or expose
    Docker's remote API.
-   Set `ONLINE_MODE=FALSE` only when TLauncher compatibility is explicitly
    configured.
-   Reuse the same server-manager interface and state machine as the
    Termux process adapter.

Example environment for Docker:

``` yaml
environment:
  EULA: "TRUE"
  TYPE: "PAPER"
  VERSION: "${MC_VERSION}"
  MEMORY: "${MC_MEMORY}"
  MAX_PLAYERS: "10"
  ONLINE_MODE: "${MC_ONLINE_MODE}"
```

Validate image and server versions at implementation time.

## 9.3 Persistent world storage

Linux host path (Docker deployment):

``` text
/opt/minecraft-discord/
├── app/
├── data/
│   ├── bot.db
│   └── server/
│       ├── world/
│       ├── world_nether/
│       ├── world_the_end/
│       └── server.properties
├── backups/
├── logs/
└── config/
```

Termux host path:

``` text
$HOME/minecraft-discord/
├── app/
├── data/
│   ├── bot.db
│   └── server/
├── backups/
├── logs/
└── config/
```

The exact paths should be configurable. On Termux, use paths inside
`$HOME` or another Termux-accessible stable location; Android `/sdcard`
paths are not guaranteed to preserve Unix permissions or support
lock/rename operations. Do not place world data inside a temporary
container or cache directory.

The world directory must survive: - Container stop/start. - Container
replacement. - Bot restart. - Linux reboot. - Application code updates.

Never run `docker compose down -v`, remove the world directory, or
delete persistent volumes during normal shutdown.

## 9.4 Graceful shutdown

Use the Minecraft server's console/RCON mechanism to issue a graceful
`stop` command. Wait for the server to save and exit. If it does not
stop within a configurable grace period, log the failure and use a
controlled container stop. Avoid force-killing a healthy server as the
normal shutdown path.

------------------------------------------------------------------------

# 10. Minecraft readiness checks

Container status is not enough.

Implement a readiness checker with bounded retries and an overall
timeout.

Suggested sequence: 1. Confirm the Java process or Docker container is running. 2. Wait for server
startup log indicating it has completed startup and is ready to accept
players. 3. Optionally verify the local Minecraft TCP port responds. 4.
Verify the configured public tunnel endpoint is active. 5. Perform an
external Minecraft status/ping check if the chosen library/provider
supports it. The external check must originate from or be performed through
a service not on the Termux device/LAN. 6. Only then mark the server
`ONLINE` and publish the address.

Use configurable timeouts, for example: - Container startup timeout:
180--300 seconds. - Minecraft readiness timeout: up to 5 minutes,
configurable. - Tunnel readiness timeout: 60--120 seconds, configurable.

Do not block the Discord event loop with synchronous Docker or network
operations. Use async APIs where available or move blocking SDK calls
into `asyncio.to_thread`.

If Minecraft is ready but the tunnel is not: - Keep the server state
distinct from public availability. - Notify Discord that the game server
started but the public connection is not ready. - Retry tunnel checks. -
Do not publish a false "ready to join" message.

------------------------------------------------------------------------

# 11. Public networking

The server must be reachable globally by friends outside the phone's LAN
and by users on independent networks. A LAN address, a local port check,
or a tunnel that is only visible locally is not sufficient.

The accepted public endpoint must:

-   Be a real public hostname/domain plus port, or a public IPv4 address
    plus port.
-   Accept TCP connections from a network outside the Android device/LAN.
-   Forward to the local Minecraft Java port and return a valid Minecraft
    response.
-   Be stable enough to publish in Discord without a connection-timeout
    guess.
-   Be rechecked before a ready announcement is sent and rechecked when
    displaying an existing server address.

CGNAT, carrier restrictions, and Android firewalls do not reliably permit
direct public port forwarding. Prefer a working TCP tunnel (Playit.gg for
MVP) that breaks out of the device network. If the tunnel cannot pass an
external reachability check, the implementation must not announce the
server as globally ready and must display a clear connectivity error.

## 11.1 Initial recommendation: Playit.gg

Use a Minecraft Java TCP tunnel. On Termux, run the provider agent through
a documented supported Android/Termux installation method and configure it
to forward to `127.0.0.1:25565` or the local server address. On Linux,
configure it to forward to the host port or Docker-published port.

Important: - Confirm the provider supports the intended Minecraft Java
TCP traffic and current account limits. - The public hostname/port may
be provider-assigned; retrieve the real values rather than inventing
them. - The tunnel must be running and externally reachable before
publishing the address. An external TCP status/ping probe or provider
health API may be used to verify it. - Decide whether the tunnel is always-on or starts with the
Minecraft server. For MVP, an always-on lightweight tunnel agent is
simpler and makes the public endpoint stable. - Keep tunnel-provider
logic behind a `NetworkProvider` interface so another provider can be
added later.

Possible interface:

``` python
class NetworkProvider(Protocol):
    async def ensure_available(self) -> None: ...
    async def get_public_endpoint(self) -> PublicEndpoint: ...
    async def health_check(self) -> bool: ...
```

Do not scrape a dashboard or depend on undocumented provider APIs. If an
official API is unavailable, document the supported manual configuration
and read the endpoint from a protected config file/environment variable.

## 11.2 Alternative: port forwarding

If the home ISP provides a public IPv4 address: - Forward TCP port 25565
from router to the Linux host. - Use dynamic DNS if the public IP
changes. - Configure firewall rules narrowly. - Do not expose SSH,
Docker API, or database ports to the internet.

CGNAT may prevent ordinary inbound port forwarding. Test this before
choosing the approach.

Cloudflare's standard HTTP reverse proxy is not a substitute for a
generic Minecraft Java TCP tunnel.

Bedrock later requires UDP forwarding and a separate configuration.
Java/Bedrock cross-play may use Geyser/Floodgate, but it is outside MVP.

------------------------------------------------------------------------

# 12. Shutdown scheduler and recovery

## 12.1 Persisted countdown

When the voice channel becomes empty: - Set
`shutdown_deadline_utc = now_utc + 900 seconds`. - Increment
`shutdown_generation`. - Persist both values. - Schedule an async task
for the remaining time.

When a user rejoins: - Increment `shutdown_generation`. - Clear
`shutdown_deadline_utc`. - Persist the updated state. - Cancel the old
task if it exists. - Update Discord status.

When the task wakes: 1. Reload the session/server state. 2. Verify its
captured generation equals the persisted generation. 3. Verify current
voice channel membership is still empty. 4. Verify the persisted
deadline has passed. 5. Acquire the lifecycle lock. 6. Re-check all
conditions. 7. Gracefully stop the server.

This prevents stale timers from stopping a server after a user has
returned.

## 12.2 Startup recovery

When the bot starts: 1. Connect to SQLite and validate schema. 2.
Connect to the configured Termux or Docker server adapter. 3. List the
managed process/container and validate its identity. 4. Compare runtime
reality with database state. 5. Reconcile missing/stale runtime IDs and
states. 6. Fetch the configured Discord
guild/channel and inspect current members. 7. Restore persistent views
for active messages. 8. Reconstruct pending shutdown tasks using
persisted deadlines. 9. If the channel is occupied, cancel pending
shutdown and share server status as appropriate. 10. If the channel is
empty and the deadline has expired, perform a safe shutdown. 11. Do not
create a new server automatically merely because the bot restarted.

The database is the application's desired state record; the Java process
or Docker container is the actual runtime state. Recovery must reconcile
both rather than blindly trusting either.

------------------------------------------------------------------------

# 13. Database design

Use SQLite with `aiosqlite` for the single-host MVP. Add schema
migrations rather than modifying tables ad hoc.

## 13.1 `guild_settings`

  ---------------------------------------------------------------------------
  Column                      Type                    Purpose
  --------------------------- ----------------------- -----------------------
  `guild_id`                  TEXT PRIMARY KEY        Discord guild

  `voice_channel_id`          TEXT NOT NULL           Monitored voice channel

  `notification_channel_id`   TEXT NOT NULL           Text channel for bot
                                                      messages

  `admin_role_id`             TEXT NULL               Authorized role

  `shutdown_delay_seconds`    INTEGER DEFAULT 900     Shutdown delay

  `prompt_timeout_seconds`    INTEGER DEFAULT 120     Prompt expiry

  `minecraft_version`         TEXT                    Selected version

  `max_players`               INTEGER                 Player limit

  `created_at`                TEXT                    UTC ISO timestamp

  `updated_at`                TEXT                    UTC ISO timestamp
  ---------------------------------------------------------------------------

## 13.2 `servers`

  -------------------------------------------------------------------------
  Column                    Type                    Purpose
  ------------------------- ----------------------- -----------------------
  `id`                      TEXT PRIMARY KEY        Internal UUID

  `guild_id`                TEXT UNIQUE NOT NULL    One shared server per
                                                    guild for MVP

  `runtime_id`              TEXT NULL               Java PID/container ID

  `runtime_name`            TEXT UNIQUE NOT NULL    Deterministic process/
                                                    container name

  `status`                  TEXT NOT NULL           Lifecycle state

  `world_path`              TEXT NOT NULL           Persistent world path

  `minecraft_version`       TEXT NOT NULL           Server version

  `server_type`             TEXT NOT NULL           PAPER initially

  `public_host`             TEXT NULL               Tunnel hostname

  `public_port`             INTEGER NULL            Public port

  `shutdown_deadline_utc`   TEXT NULL               Persisted deadline

  `shutdown_generation`     INTEGER NOT NULL        Stale timer protection
                            DEFAULT 0               

  `last_error`              TEXT NULL               Safe error summary

  `created_at`              TEXT NOT NULL           UTC timestamp

  `updated_at`              TEXT NOT NULL           UTC timestamp

  `stopped_at`              TEXT NULL               Last stop time
  -------------------------------------------------------------------------

## 13.3 `sessions`

  Column                Type               Purpose
  --------------------- ------------------ --------------------------
  `id`                  TEXT PRIMARY KEY   Session UUID
  `guild_id`            TEXT NOT NULL      Discord guild
  `server_id`           TEXT NOT NULL      Associated shared server
  `voice_channel_id`    TEXT NOT NULL      Monitored channel
  `status`              TEXT NOT NULL      ACTIVE / ENDED
  `prompt_message_id`   TEXT NULL          Prompt message
  `status_message_id`   TEXT NULL          Status message
  `started_at`          TEXT NOT NULL      UTC timestamp
  `ended_at`            TEXT NULL          UTC timestamp

Store Discord snowflake IDs as strings or integers consistently. Store
timestamps in UTC ISO-8601 format. Add indexes for guild, state, and
deadline lookups.

For the MVP, enforce one server per guild with a unique `guild_id` in
`servers`. If later supporting multiple groups/voice channels, change
the uniqueness model through a migration.

------------------------------------------------------------------------

# 14. Configuration and secrets

Use `.env` for local configuration and a protected environment file for
systemd. Never commit `.env`.

Example `.env.example`:

``` dotenv
# Discord
DISCORD_BOT_TOKEN=
DISCORD_GUILD_ID=
VOICE_CHANNEL_ID=
NOTIFICATION_CHANNEL_ID=
ADMIN_ROLE_ID=

# Minecraft
MC_VERSION=
MC_SERVER_TYPE=PAPER
MC_MEMORY=3G
MC_MAX_PLAYERS=10
MC_DIFFICULTY=normal
MC_GAME_MODE=survival
MC_VIEW_DISTANCE=8
MC_SIMULATION_DISTANCE=6
MC_EULA_ACCEPTED=false
MC_ONLINE_MODE=true
TLAUNCHER_COMPATIBLE=false
MC_WHITE_LIST=true
MC_SERVER_JAR=/data/server/paper.jar
JAVA_EXECUTABLE=java
JAVA_XMX=3G
JAVA_XMS=1G

# Lifecycle
SHUTDOWN_DELAY_SECONDS=900
PROMPT_TIMEOUT_SECONDS=120
STARTUP_TIMEOUT_SECONDS=300
STOP_GRACE_SECONDS=60

# Server runtime / storage
SERVER_ADAPTER=termux
DOCKER_CONTAINER_NAME=discord-minecraft
MINECRAFT_DATA_DIR=$HOME/minecraft-discord/data/server
TERMUX_WAKE_LOCK=false

# Network
NETWORK_PROVIDER=playit
MINECRAFT_PUBLIC_HOST=
# Optional; defaults to 25565 when MINECRAFT_PUBLIC_HOST is set.
MINECRAFT_PUBLIC_PORT=

# Database
DATABASE_PATH=$HOME/minecraft-discord/data/bot.db

# Logging
LOG_LEVEL=INFO
```

Validate all settings at startup. Fail with a clear error if required
values are missing or malformed.

Do not store the Discord token or tunnel credentials in SQLite, Discord
messages, logs, or source control.

Minecraft EULA: - The administrator must explicitly review and accept
the Minecraft EULA before enabling the server. - Do not silently set
acceptance on the user's behalf. - Make the accepted setting explicit
and document it in setup instructions.

------------------------------------------------------------------------

# 15. Dependencies and implementation standards

Suggested Python dependencies (verify current compatible versions during
implementation and pin tested versions in the lock/requirements file):

``` text
discord.py
aiosqlite
docker
python-dotenv
pydantic
pydantic-settings
psutil
pytest
pytest-asyncio
```

Optional: - A maintained Minecraft status/ping library for external
endpoint checks. - An RCON client if using RCON for graceful shutdown. -
`ruff` for linting and formatting. - `mypy` or pyright for type
checking.

Standards: - Python 3.12+ on Linux or the newest tested Termux-supported
Python 3.x release. - Termux must use ARM64-compatible Java and packages.
- Type hints for public functions and service
interfaces. - Async Discord/database operations. - Avoid blocking the
event loop. - Structured logging with timestamps and severity. - No
secrets in logs. - Clear domain-specific exceptions. - Small modules
with one responsibility. - Dependency injection for
Docker/network/database adapters. - Unit tests for state transitions and
timers. - Integration tests for Docker and database behaviour. -
Comments should explain non-obvious logic, not restate each line. - No
placeholder implementations in the final deliverable. - No fake success
messages or hardcoded public IP/hostname. - No shell command assembled
from untrusted Discord input.

------------------------------------------------------------------------

# 16. Discord application setup

The implementation guide must walk the owner through:

1.  Creating a Discord application in the Discord Developer Portal.
2.  Creating a bot user and securely copying the token.
3.  Enabling the `GUILD_VOICE_STATES` gateway intent.
4.  Enabling required guild/application command scopes.
5.  Inviting the bot to the target server with only the necessary
    permissions:
    -   View Channels.
    -   Send Messages.
    -   Embed Links.
    -   Read Message History.
    -   Use Application Commands.
6.  Ensuring the bot can view the monitored voice channel.
7.  Configuring the voice channel and notification text channel using
    `/minecraft setup` or environment variables.
8.  Testing that voice-state events are received.

The bot does not need to join the voice channel, receive audio, or use
the Message Content privileged intent for this design.

------------------------------------------------------------------------

# 17. Deployment

## 17.1 Primary Termux deployment

Keep the application, Minecraft data, backups, and configuration under
`$HOME/minecraft-discord`.

Suggested layout:

``` text
$HOME/minecraft-discord/
├── app/
├── data/
│   ├── bot.db
│   └── server/
├── backups/
├── logs/
└── config/
    └── bot.env
```

Installation requirements:

1.  Install Termux packages: `python`, `git`, `openjdk-21` (or a currently
    available compatible Java package), `which`, `curl`, `nano`, and
    `termux-services` if it is used.
2.  Create a virtual environment with `python -m venv`.
3.  Install pinned Python dependencies.
4.  Put Discord and networking secrets in a protected `bot.env`.
5.  Start the bot with `scripts/start_termux.sh` or a termux-services
    supervised process.
6.  Run `termux-wake-lock` before starting the server for unattended
    sessions. Configure Android battery restrictions so Termux is not
    suspended.
7.  Verify that incoming Minecraft traffic can reach port 25565. For
    Termux, document the tested tunnel or LAN access method; do not assume
    Android NAT or CGNAT permits direct forwarding.
8.  Add and enable an Android notification/foreground-service wrapper only
    if required by the Android build and available Termux integration.
    The bot must report a stopped or suspended process rather than
    claiming readiness.

Keep the server and bot as unprivileged Termux processes. Do not allow
Discord users to pass arbitrary image names,
volume paths, environment variables, shell commands, or Docker
options. Validate all user-configurable settings against allowlists
and limits. Expose only the required Minecraft TCP endpoint/tunnel.
Backups must be stored outside the live world directory. Protect
`.env`, database, logs, and backups with
restrictive file permissions.

## 17.2 Optional Linux/Docker deployment

Linux hosts may use Docker and systemd. Use a dedicated Linux user such
as `mcbot`. Do not expose Docker's TCP API or grant unrestricted Docker
socket access to Discord-triggered code.

### systemd service example

``` ini
[Unit]
Description=Discord Minecraft Server Manager
After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
User=mcbot
WorkingDirectory=/opt/minecraft-discord/app
EnvironmentFile=/opt/minecraft-discord/config/bot.env
ExecStart=/opt/minecraft-discord/app/.venv/bin/python bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Adjust the service user and paths to match the actual installation. If
Docker access is delegated through a restricted helper, configure the
service to use that helper rather than granting broad Docker access.

Useful commands:

``` bash
sudo systemctl daemon-reload
sudo systemctl enable --now minecraft-discord-bot
sudo systemctl status minecraft-discord-bot
sudo journalctl -u minecraft-discord-bot -f
```

------------------------------------------------------------------------

# 18. Backups and data safety

Minimum MVP backup behaviour: - Provide `/minecraft backup` for
administrators. - Optionally schedule backups at a configurable
interval. - Use a safe Minecraft save procedure before copying live
world files. - Create timestamped archives. - Store backups outside the
live world directory. - Keep a configurable number of backups. - Log
backup result and size. - Provide a documented restore procedure. -
Never delete the only valid backup automatically.

For consistent live backups, use RCON/console save commands or briefly
stop the server before copying world files. Do not assume copying a
changing world directory is always consistent.

The normal 15-minute shutdown must preserve all world data.

------------------------------------------------------------------------

# 19. Testing strategy and acceptance criteria

The project is not complete just because the bot logs in. All of the
following must be tested.

## 19.1 Voice behaviour

  Test                                          Expected result
  --------------------------------------------- ---------------------------------
  First human joins empty monitored channel     Exactly one prompt
  Second human joins                            No second prompt
  Third human joins                             No second prompt
  Bot account joins                             No prompt
  User switches into monitored channel          Count as join
  User switches out                             Update membership
  User leaves and returns while others remain   No new prompt
  Last human leaves                             Start 900-second countdown
  User rejoins during countdown                 Cancel countdown
  Channel remains empty for 900 seconds         Stop server
  User joins after shutdown                     Offer to start persistent world

## 19.2 Creation and concurrency

  Test                             Expected result
  -------------------------------- --------------------------------------
  One user clicks Create           One server operation
  Two users click simultaneously   One container only
  Button clicked twice             Idempotent response
  Prompt expired                   Clear expired response
  Server already online            Share existing address
  Server stopped                   Start existing world
  Docker unavailable               Useful Discord error
  Disk space insufficient          Refuse creation safely
  Host memory insufficient         Refuse or use configured safe policy

## 19.3 Recovery

  -----------------------------------------------------------------------
  Test                                Expected result
  ----------------------------------- -----------------------------------
  Bot restarts while Minecraft online Reconcile and report online

  Bot restarts during countdown       Restore deadline

  Host reboots                        Reconcile container and world

  Container crashes                   Detect and notify

  Tunnel goes offline                 Report network unavailable, not
                                      falsely ready

  Discord temporarily disconnects     Reconnect and reconcile channel
                                      membership

  Database state differs from Docker  Safe reconciliation, no duplicate
                                      container
  -----------------------------------------------------------------------

## 19.4 Definition of done

The MVP is accepted only when: - A first user joining the configured
empty voice channel triggers one prompt. - Additional users do not
create duplicate prompts. - A valid click starts exactly one shared
server. - The server uses persistent storage. - The bot waits for
Minecraft readiness. - The bot verifies the public address is reachable
externally before announcing readiness. - Everyone can manually copy the correct
connection address. - Leaving the voice channel starts a persisted
15-minute countdown. - Rejoining cancels the countdown. - The server
gracefully stops after the full empty interval. - The world remains
intact and can be started again. - Bot restart does not lose
server/session state. - Administrative commands enforce permissions. -
Tests pass and deployment instructions work on the target Termux host;
optional Linux/Docker instructions pass when that adapter is enabled.

------------------------------------------------------------------------

# 20. Implementation phases

Build incrementally. Do not generate the entire project in one
unverified step.

## Phase 1 --- Project foundation and Discord connection

Deliver: - Project structure. - Configuration validation. - Logging. -
Discord client. - Voice-state intent. - `/minecraft setup` or initial
channel configuration. - Voice join/leave detection. - Unit tests for
first-join and last-leave logic.

Do not implement the live server adapter yet. Use a fake server manager.

**Exit criteria:** The bot reliably detects first human join and last
human leave without duplicate prompts.

## Phase 2 --- Discord UI and session management

Deliver: - Prompt embed. - Create/Start and Not Now buttons. -
Interaction validation. - Session manager. - Persistent view
registration. - Prompt expiry. - Database schema and repositories.

Use a fake Minecraft service.

**Exit criteria:** The complete Discord interaction works without
launching a real Minecraft server.

## Phase 3 --- Termux process and persistent Minecraft world

Deliver: - Termux Java process adapter. - Validated server configuration.
- Deterministic PID/process identity. - Persistent world mapping. -
Create/start/stop/status/log operations. - Readiness checker. - Android
resource checks. - Graceful shutdown. - Optional Docker adapter afterward.

**Exit criteria:** The bot can create a real local Paper server, detect
readiness, stop it, and start the same world again.

## Phase 4 --- Public networking

Deliver: - Network-provider interface. - Playit configuration and
documented setup. - Public endpoint retrieval/configuration. - Tunnel
health checks. - External endpoint validation. - Discord ready
notification.

**Exit criteria:** A friend outside the home network can connect using
the address posted by Discord.

## Phase 5 --- Automatic lifecycle and recovery

Deliver: - Persisted 900-second shutdown deadline. - Generation-based
stale timer protection. - Rejoin cancellation. - Startup recovery. -
Runtime/database reconciliation. - Crash and network failure
notifications.

**Exit criteria:** All timer, restart, and recovery tests pass.

## Phase 6 --- Production hardening

Deliver: - Admin commands. - Backup and restore. - Resource limits. -
Security hardening. - Termux wake-lock and service guidance. -
Optional Linux systemd/Docker deployment. - Installation scripts. -
Full README. - Unit and integration tests. - Operational troubleshooting
guide.

**Exit criteria:** A fresh Termux installation can be configured and
operated using the documentation. The optional Linux path must pass the
same lifecycle tests.

------------------------------------------------------------------------

# 21. Master prompt for your AI coding assistant

Copy the prompt below into VS Code Copilot Agent mode, Cursor Agent,
Claude Code, or another coding agent after opening an empty project
folder.

------------------------------------------------------------------------

## MASTER BUILD PROMPT

You are a senior Python software architect and implementation engineer.
Build a complete, maintainable, production-oriented Discord bot that
manages a persistent shared Minecraft Java server on Android/Termux.
The primary implementation target is Android/Termux. Linux/Docker is an
optional adapter, not a prerequisite.

Read this entire project specification before writing code. Treat the
confirmed product decisions and acceptance criteria as mandatory.

### Product behaviour

The bot monitors one configured Discord voice channel.

When the first non-bot human enters an empty monitored channel: 1.
Detect the zero-to-one human membership transition. 2. Check the
persisted server and session state. 3. If a server is already online,
publish or refresh its connection details. 4. If a server exists but is
stopped, offer to start the existing world. 5. If no server exists,
offer to create it. 6. Post only one prompt for the session.

The prompt contains: - Create / Start Server. - Not Now.

Any authorized human currently in the monitored voice channel may accept
the prompt. The first valid click claims the operation. Concurrent
clicks must never create duplicate servers.

After acceptance: 1. Validate the session and request. 2. Check disk
space and available host memory. 3. Acquire the lifecycle lock and claim
the operation transactionally. 4. Create or start the single shared
Minecraft Paper server using the Termux Java adapter, or the Docker adapter
when `SERVER_ADAPTER=docker`. 5. Mount a persistent world
directory. 6. Wait for Minecraft readiness. 7. Verify the public TCP
tunnel/endpoint externally, not only from the Termux device or LAN.
8. Publish the real hostname and port in Discord only after external
reachability succeeds. 9.
Update the existing progress message where practical.

When the last human leaves: 1. Persist a shutdown deadline 900 seconds
in the future. 2. Increment a shutdown-generation token. 3. Notify
Discord that shutdown is pending. 4. If someone rejoins, invalidate the
old timer and restore online status. 5. If the deadline expires and the
channel is still empty, re-check state and membership under the
lifecycle lock. 6. Gracefully stop Minecraft. 7. Preserve the world and
mark the server stopped.

The next session must start the same world. Never delete the world
during normal shutdown.

### Technical requirements

-   Python 3.12+ on Linux or a pinned Termux-supported Python 3.x release.
-   discord.py 2.x.
-   SQLite using aiosqlite.
-   A Termux-native Java process manager as the primary server adapter.
-   A Docker adapter for optional Linux deployment only.
-   Paper Java Edition server.
-   Persistent host-mounted world data.
-   Playit.gg TCP tunnel initially, behind a network-provider interface.
-   The final Discord address must pass an external global reachability
    check; never publish a local-only or unverified endpoint as ready.
-   Termux deployment with termux-services or a supervised foreground
    process; optional Linux/systemd deployment.
-   Explicit TLauncher/offline-mode support behind configuration and
    allowlist validation.
-   Structured logs and validated environment configuration.
-   Type hints and clear module responsibilities.
-   Async-safe implementation; do not block the Discord event loop.
-   Unit tests and integration tests.
-   Persistent Discord views where needed.
-   Recovery/reconciliation after bot and host restarts.

### Architecture requirements

Follow the folder structure and boundaries in this document.

Discord event handlers must not directly run Java/Docker commands or SQL.
They should call application services.

Use: - Domain models and enums for state. - A centralized state
machine. - Session manager for Discord voice sessions. - Server manager
for create/start/stop coordination. - Termux Java process manager for
direct operations. - Optional Docker manager implementing the same
interface. - Network provider for public endpoint handling. -
Repository classes for persistence. - Shutdown scheduler with persisted
deadline and generation checks. - Recovery manager for startup
reconciliation.

Use dependency injection so Docker and networking can be replaced by
fakes in tests.

### Safety and security requirements

-   Never expose Docker's remote API.
-   Do not mount the Docker socket inside Minecraft.
-   Do not accept arbitrary shell commands or Docker arguments from
    Discord.
-   Restrict administrative operations by Discord role.
-   Validate guild, channel, session, and user state on every button
    interaction.
-   Keep secrets out of source control, database, Discord messages, and
    logs.
-   Do not publish the server as ready until Minecraft and public
    connectivity have been verified.
-   Use resource limits.
-   Use persistent storage.
-   Never delete the world or backups as part of normal stop/start.
-   Do not silently accept the Minecraft EULA. Require explicit
    administrator configuration.
-   Never hardcode a fabricated public hostname or port.
-   Do not claim that a Discord button can copy text to the user's
    clipboard.

### Development process --- mandatory

Do not attempt to write the entire application in one giant response.

1.  Inspect the project directory.
2.  Create a concise implementation plan.
3.  Create the project skeleton and configuration.
4.  Implement Phase 1 only.
5.  Run tests and fix failures.
6.  Explain which files were created and how to run the phase.
7.  Continue phase by phase, preserving existing decisions and code.
8.  After each phase, run formatting, linting, type checks where
    configured, and relevant tests.
9.  Do not leave fake methods, TODO-only business logic, or mock success
    paths in production code.
10. Use fakes only in tests.
11. Before using any external image/API feature, check its current
    documentation and configuration.
12. If a required external credential or account setup is unavailable,
    implement a clean interface and document the exact manual
    configuration required. Never invent credentials or API behaviour.
13. Do not silently change product requirements. Explain any unavoidable
    technical limitation and propose the smallest safe alternative.
14. Keep README and `.env.example` updated as the implementation
    evolves.

### Final deliverables

The finished repository must contain: - Complete source code. - Clean
modular project structure. - `.env.example`. - dependency and version
configuration. - SQLite schema/migrations. - Termux Java and optional
Docker/Minecraft configuration. - Termux installation/deployment scripts
and optional systemd service example. - Backup and restore scripts. -
Unit and integration tests. - README with Discord application setup,
Minecraft EULA requirement, TLauncher/offline-mode security, networking
setup, environment configuration, Termux deployment, optional Linux
deployment, operations, and troubleshooting.

### Final acceptance test

Demonstrate the full workflow:

A user joins an empty voice channel -\> one Discord prompt appears -\>
user clicks Create Server -\> one persistent Paper server starts -\>
readiness and public connectivity are verified -\> Discord displays the
real connection address -\> multiple users can join the shared world, including a verified
TLauncher/offline-mode client when that mode is explicitly enabled -\>
everyone leaves -\> 15-minute countdown starts -\> a rejoin cancels it
-\> a later empty period completes -\> Minecraft stops gracefully -\>
world remains intact -\> next voice session starts that same world.

Do not declare the project complete until the acceptance criteria in
this specification have been tested.

------------------------------------------------------------------------

# 22. Important implementation notes

1.  **Start with Java Edition only.** Add Bedrock and Geyser only after
    the Java workflow is stable.
2.  **Keep the tunnel configuration simple initially.** A manually
    configured, always-on Playit tunnel is acceptable for MVP if the
    provider's supported API is not available. The bot must still verify
    endpoint health.
3.  **Do not confuse a Discord voice session with a Minecraft world.**
    Many Discord sessions can use the same persistent world over time.
4.  **Do not create a new world on every session.** Create once, then
    start/stop the same persistent data.
5.  **Do not trust only in-memory timers or flags.** Persist state and
    reconcile it after restarts.
6.  **Protect the Android host and server.** Restrict Discord operations,
    offline-mode usernames, and any optional Docker access to predefined
    allowlisted actions.
7.  **Do not over-engineer the first release.** A single guild, one
    voice lobby, one shared server, SQLite, one Termux Java process adapter,
    and one network provider are enough.
8.  **Keep TLauncher compatibility explicit and secure.** Offline mode is
    an authentication trade-off, not the default. Use a whitelist and
    backed-up world data when it is enabled.

------------------------------------------------------------------------

# 23. Reference documentation to consult during implementation

Use official/current documentation rather than relying on remembered API
details:

-   discord.py documentation: https://discordpy.readthedocs.io/
-   Discord Developer Portal:
    https://discord.com/developers/applications
-   Discord Gateway intents:
    https://discord.com/developers/docs/events/gateway
-   Docker Engine documentation: https://docs.docker.com/engine/
-   Docker SDK for Python: https://docker-py.readthedocs.io/
-   itzg Minecraft Server image documentation:
    https://docker-minecraft-server.readthedocs.io/
-   Playit documentation: https://playit.gg/
-   Python asyncio documentation:
    https://docs.python.org/3/library/asyncio.html
-   SQLite documentation: https://www.sqlite.org/docs.html
-   Termux wiki: https://wiki.termux.com/
-   Termux packages: https://packages.termux.dev/
-   Termux:Bot: https://wiki.termux.com/wiki/Termux-services
-   systemd service documentation:
    https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html

External provider features, supported Minecraft versions, image tags,
and Discord API details can change. Verify current documentation when
implementing those integrations.

------------------------------------------------------------------------

# End of specification

**Build philosophy:** Reliable lifecycle management first, polished
Discord experience second, extra features later. The MVP should be easy
to understand, safe to operate on a home server, and simple to extend
without rewriting the architecture.
