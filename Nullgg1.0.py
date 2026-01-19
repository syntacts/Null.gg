import discord
from discord.ext import commands, tasks
import aiohttp
import asyncio
from datetime import datetime

# Configuration
DISCORD_TOKEN = "YOUR_DISCORD_BOT_TOKEN"
RIOT_API_KEY = "YOUR_RIOT_API_KEY"
NOTIFICATION_CHANNEL_ID = None  # Will be set with !notifications command
CHECK_INTERVAL = 60  # Check every 60 seconds

# Accounts to monitor (format: "GameName#TagLine")
MONITORED_ACCOUNTS = [
    "PlayerName#NA1",
    "AnotherPlayer#NA1"
]

# API endpoints
RIOT_AMERICAS_URL = "https://americas.api.riotgames.com"
RIOT_NA_URL = "https://na1.api.riotgames.com"

# Store last match IDs to avoid duplicates
last_matches = {}

class LeagueTrackerBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix='!', intents=intents)
        self.session = None
    
    async def setup_hook(self):
        self.session = aiohttp.ClientSession()
        self.check_matches_task.start()
    
    async def close(self):
        self.check_matches_task.cancel()
        if self.session:
            await self.session.close()
        await super().close()
    
    async def get_puuid(self, game_name, tag_line):
        """Get PUUID from Riot ID"""
        url = f"{RIOT_AMERICAS_URL}/riot/account/v1/accounts/by-riot-id/{game_name}/{tag_line}"
        headers = {"X-Riot-Token": RIOT_API_KEY}
        
        async with self.session.get(url, headers=headers) as resp:
            if resp.status == 200:
                data = await resp.json()
                return data.get('puuid')
            return None

    async def get_summoner_info(self, puuid):
        """Get summoner info from PUUID"""
        url = f"{RIOT_NA_URL}/lol/summoner/v4/summoners/by-puuid/{puuid}"
        headers = {"X-Riot-Token": RIOT_API_KEY}
        
        async with self.session.get(url, headers=headers) as resp:
            if resp.status == 200:
                return await resp.json()
            return None

    async def get_recent_matches(self, puuid, count=5):
        """Get recent match IDs"""
        url = f"{RIOT_AMERICAS_URL}/lol/match/v5/matches/by-puuid/{puuid}/ids"
        params = {"start": 0, "count": count}
        headers = {"X-Riot-Token": RIOT_API_KEY}
        
        async with self.session.get(url, headers=headers, params=params) as resp:
            if resp.status == 200:
                return await resp.json()
            return []

    async def get_match_details(self, match_id):
        """Get match details"""
        url = f"{RIOT_AMERICAS_URL}/lol/match/v5/matches/{match_id}"
        headers = {"X-Riot-Token": RIOT_API_KEY}
        
        async with self.session.get(url, headers=headers) as resp:
            if resp.status == 200:
                return await resp.json()
            return None

    def format_match_embed(self, match_data, puuid, riot_id):
        """Create Discord embed for match"""
        info = match_data['info']
        
        # Find the player's data
        participant = None
        for p in info['participants']:
            if p['puuid'] == puuid:
                participant = p
                break
        
        if not participant:
            return None
        
        # Determine win/loss
        won = participant['win']
        color = discord.Color.green() if won else discord.Color.red()
        result = "Victory" if won else "Defeat"
        
        # Create embed
        embed = discord.Embed(
            title=f"New Game Detected: {riot_id}",
            color=color,
            timestamp=datetime.fromtimestamp(info['gameEndTimestamp'] / 1000)
        )
        
        # Game info
        game_mode = info['gameMode']
        duration = f"{info['gameDuration'] // 60}m {info['gameDuration'] % 60}s"
        
        embed.add_field(name="Result", value=result, inline=True)
        embed.add_field(name="Mode", value=game_mode, inline=True)
        embed.add_field(name="Duration", value=duration, inline=True)
        
        # Champion and KDA
        champion = participant['championName']
        kills = participant['kills']
        deaths = participant['deaths']
        assists = participant['assists']
        kda = f"{kills}/{deaths}/{assists}"
        
        embed.add_field(name="Champion", value=champion, inline=True)
        embed.add_field(name="KDA", value=kda, inline=True)
        
        # CS and damage
        cs = participant['totalMinionsKilled'] + participant['neutralMinionsKilled']
        damage = f"{participant['totalDamageDealtToChampions']:,}"
        
        embed.add_field(name="CS", value=str(cs), inline=True)
        embed.add_field(name="Damage", value=damage, inline=True)
        
        # Match ID for reference
        embed.set_footer(text=f"Match ID: {match_data['metadata']['matchId']}")
        
        return embed

    @tasks.loop(seconds=CHECK_INTERVAL)
    async def check_matches_task(self):
        """Periodically check for new matches"""
        if NOTIFICATION_CHANNEL_ID is None:
            return
        
        channel = self.get_channel(NOTIFICATION_CHANNEL_ID)
        if not channel:
            return
        
        for account in MONITORED_ACCOUNTS:
            try:
                game_name, tag_line = account.split('#')
                
                # Get PUUID
                puuid = await self.get_puuid(game_name, tag_line)
                if not puuid:
                    continue
                
                # Get recent matches
                matches = await self.get_recent_matches(puuid, count=1)
                if not matches:
                    continue
                
                latest_match = matches[0]
                
                # Check if this is a new match
                if account not in last_matches:
                    last_matches[account] = latest_match
                    continue
                
                if latest_match != last_matches[account]:
                    # New match found!
                    match_data = await self.get_match_details(latest_match)
                    if match_data:
                        embed = self.format_match_embed(match_data, puuid, account)
                        if embed:
                            await channel.send(embed=embed)
                    
                    last_matches[account] = latest_match
            
            except Exception as e:
                print(f"Error checking {account}: {e}")
            
            # Small delay to avoid rate limiting
            await asyncio.sleep(1)

    @check_matches_task.before_loop
    async def before_check(self):
        await self.wait_until_ready()

bot = LeagueTrackerBot()

@bot.event
async def on_ready():
    print(f'{bot.user} is now online!')
    print(f'Monitoring {len(MONITORED_ACCOUNTS)} accounts')

@bot.command()
async def notifications(ctx):
    """Set the current channel as the notification channel"""
    global NOTIFICATION_CHANNEL_ID
    NOTIFICATION_CHANNEL_ID = ctx.channel.id
    await ctx.send(f"✅ Notifications will now be sent to {ctx.channel.mention}")

@bot.command()
async def add(ctx, *, riot_id: str):
    """Add an account to monitor"""
    if '#' not in riot_id:
        await ctx.send("Invalid format! Use: GameName#TAG")
        return
    
    if riot_id not in MONITORED_ACCOUNTS:
        MONITORED_ACCOUNTS.append(riot_id)
        await ctx.send(f"Now monitoring: {riot_id}")
    else:
        await ctx.send(f"Already monitoring: {riot_id}")

@bot.command()
async def remove(ctx, *, riot_id: str):
    """Remove an account from monitoring"""
    if riot_id in MONITORED_ACCOUNTS:
        MONITORED_ACCOUNTS.remove(riot_id)
        if riot_id in last_matches:
            del last_matches[riot_id]
        await ctx.send(f"Stopped monitoring: {riot_id}")
    else:
        await ctx.send(f"Not monitoring: {riot_id}")

@bot.command()
async def check(ctx):
    """Manually check for new matches right now"""
    if NOTIFICATION_CHANNEL_ID is None:
        await ctx.send("❌ No notification channel set! Use `!notifications` first.")
        return
    
    if not MONITORED_ACCOUNTS:
        await ctx.send("❌ No accounts being monitored! Use `!add` to add accounts.")
        return
    
    await ctx.send("🔍 Checking for new matches...")
    
    channel = bot.get_channel(NOTIFICATION_CHANNEL_ID)
    if not channel:
        await ctx.send("❌ Could not find notification channel!")
        return
    
    found_matches = 0
    
    for account in MONITORED_ACCOUNTS:
        try:
            game_name, tag_line = account.split('#')
            
            # Get PUUID
            puuid = await bot.get_puuid(game_name, tag_line)
            if not puuid:
                await ctx.send(f"⚠️ Could not find account: {account}")
                continue
            
            # Get recent matches
            matches = await bot.get_recent_matches(puuid, count=1)
            if not matches:
                continue
            
            latest_match = matches[0]
            
            # Check if this is a new match
            if account not in last_matches:
                last_matches[account] = latest_match
                # Post the match since it's the first time tracking
                match_data = await bot.get_match_details(latest_match)
                if match_data:
                    embed = bot.format_match_embed(match_data, puuid, account)
                    if embed:
                        await channel.send(embed=embed)
                        found_matches += 1
                continue
            
            if latest_match != last_matches[account]:
                # New match found!
                match_data = await bot.get_match_details(latest_match)
                if match_data:
                    embed = bot.format_match_embed(match_data, puuid, account)
                    if embed:
                        await channel.send(embed=embed)
                        found_matches += 1
                
                last_matches[account] = latest_match
        
        except Exception as e:
            await ctx.send(f"❌ Error checking {account}: {e}")
        
        await asyncio.sleep(1)
    
    if found_matches > 0:
        await ctx.send(f"✅ Found {found_matches} new match(es)!")
    else:
        await ctx.send("✅ Check complete! No new matches found.")

@bot.command()
async def list(ctx):
    """List all monitored accounts"""
    embed = discord.Embed(title="League Tracker Status", color=discord.Color.blue())
    
    # Notification channel
    if NOTIFICATION_CHANNEL_ID:
        channel = bot.get_channel(NOTIFICATION_CHANNEL_ID)
        channel_mention = channel.mention if channel else "Unknown"
        embed.add_field(name="📢 Notification Channel", value=channel_mention, inline=False)
    else:
        embed.add_field(name="📢 Notification Channel", value="Not set (use !notifications)", inline=False)
    
    # Monitored accounts
    if MONITORED_ACCOUNTS:
        accounts = "\n".join(MONITORED_ACCOUNTS)
        embed.add_field(name="👥 Monitored Accounts", value=accounts, inline=False)
    else:
        embed.add_field(name="👥 Monitored Accounts", value="None (use !add)", inline=False)
    
    await ctx.send(embed=embed)

if __name__ == "__main__":
    try:
        bot.run(DISCORD_TOKEN)
    except Exception as e:
        print(f"Error: {e}")
        input("Press Enter to exit...")