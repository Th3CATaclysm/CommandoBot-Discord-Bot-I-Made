import os
import json
import random
import discord
import string
import urllib.parse
import ast
import math
import operator
import asyncio
import re
import time
from discord.ext import commands, tasks
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("TOKEN")

# --- Setup intents ---
intents = discord.Intents.default()
intents.message_content = True
intents.members = True 

# Allowed operators for safe evaluation
ALLOWED_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
}

# Allowed math functions
SAFE_FUNCTIONS = {
    "sqrt": math.sqrt,
    "pow": pow,
    "abs": abs,
    "round": round,
}

# Variables store (per user)
user_vars = {}

def safe_eval(expr, user_id):
    """Safely evaluate a mathematical expression with limited scope."""
    expr = expr.replace("^", "**").replace("√", "sqrt")  # user-friendly symbols
    tree = ast.parse(expr, mode="eval")

    def eval_node(node):
        if isinstance(node, ast.Expression):
            return eval_node(node.body)
        elif isinstance(node, ast.Constant):  # numbers
            return node.value
        elif isinstance(node, ast.BinOp):
            if type(node.op) not in ALLOWED_OPERATORS:
                raise ValueError("Operator not allowed.")
            return ALLOWED_OPERATORS[type(node.op)](eval_node(node.left), eval_node(node.right))
        elif isinstance(node, ast.UnaryOp):
            if type(node.op) not in ALLOWED_OPERATORS:
                raise ValueError("Operator not allowed.")
            return ALLOWED_OPERATORS[type(node.op)](eval_node(node.operand))
        elif isinstance(node, ast.Name):
            if node.id in user_vars.get(user_id, {}):
                return user_vars[user_id][node.id]
            raise ValueError(f"Unknown variable '{node.id}'")
        elif isinstance(node, ast.Call):
            func = node.func.id
            if func not in SAFE_FUNCTIONS:
                raise ValueError(f"Function '{func}' not allowed.")
            args = [eval_node(arg) for arg in node.args]
            return SAFE_FUNCTIONS[func](*args)
        else:
            raise ValueError("Invalid expression.")

    return eval_node(tree.body)

# --- Autorole thresholds: {role_name: required_all_time_xp} ---
XP_ROLES = {
    "1,000 xp": 1000,
    "5,000 xp": 5000,
    "10,000 xp": 10000,
    "50,000 xp LEGEND": 50000
}

# --- Create bot instance ---
bot = commands.Bot(command_prefix="^", intents=intents)

# --- XP data file ---
XP_FILE = "xp_data.json"

def load_xp():
    if os.path.exists(XP_FILE):
        with open(XP_FILE, "r") as f:
            return json.load(f)
    return {}

def save_xp(data):
    with open(XP_FILE, "w") as f:
        json.dump(data, f, indent=4)

xp_data = load_xp()

def get_guild_data(guild_id):
    """Ensure each guild has its own XP section."""
    guild_id = str(guild_id)
    if guild_id not in xp_data:
        xp_data[guild_id] = {
            "all": {},
            "daily": {},
            "weekly": {},
            "last_reset": str(datetime.utcnow().date())
        }
    return xp_data[guild_id]

# --- Track last XP gain times (in memory only) ---
last_xp_gain = {}

# --- Background task to reset daily/weekly XP ---
@tasks.loop(hours=1)
async def reset_xp():
    global xp_data
    now = datetime.utcnow()
    for guild_id, guild_data in xp_data.items():
        last_reset = datetime.fromisoformat(guild_data.get("last_reset", str(now.date()))).date()
        if now.date() > last_reset:
            guild_data["daily"] = {}
            if now.isocalendar()[1] != last_reset.isocalendar()[1]:
                guild_data["weekly"] = {}
            guild_data["last_reset"] = str(now.date())
    save_xp(xp_data)

# --- Bot ready event ---
@bot.event
async def on_ready():
    reset_xp.start()
    for guild in bot.guilds:
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
    print(f"✅ Logged in as {bot.user}")

# --- XP system: message event ---
@bot.event
async def on_message(message):
    if message.author.bot:
        return
    # --- Respond to "commandobot" mentions ---
    trigger_words = ["commandobot", "Commandobot", "commandoBot", "CommandoBot", "commando", "Commando", "cmdo", "cmdobot"]
    if any(word in message.content for word in trigger_words):
        await message.channel.send("wsp bbg <:Commando:1438271810545127516>")
    
    # --- XP Gain stuff ---
    user_id = str(message.author.id)
    now = datetime.utcnow()

    # 1 minute cooldown
    if user_id in last_xp_gain:
        last_gain = last_xp_gain[user_id]
        if now - last_gain < timedelta(minutes=1):
            await bot.process_commands(message)
            return

    last_xp_gain[user_id] = now
    xp_gain = random.randint(10, 30)

    guild_data = get_guild_data(message.guild.id)
    guild_data["all"][user_id] = guild_data["all"].get(user_id, 0) + xp_gain
    guild_data["daily"][user_id] = guild_data["daily"].get(user_id, 0) + xp_gain
    guild_data["weekly"][user_id] = guild_data["weekly"].get(user_id, 0) + xp_gain

    save_xp(xp_data)

    # Autorole check
    await check_autoroles(message.author, guild_data)
    
    # --- Process commands ---
    await bot.process_commands(message)

# --- Autorole assignment ---
async def check_autoroles(member, guild_data):
    all_xp = guild_data["all"].get(str(member.id), 0)
    guild = member.guild

    for role_name, xp_required in XP_ROLES.items():
        role = discord.utils.get(guild.roles, name=role_name)
        if role and all_xp >= xp_required and role not in member.roles:
            try:
                await member.add_roles(role, reason="XP threshold reached")
                print(f"Assigned role {role_name} to {member.display_name}")
            except discord.Forbidden:
                print(f"Cannot assign role {role_name} to {member.display_name}: missing permissions")

# --- Helper to format leaderboard ---
def format_leaderboard(data, guild, title):
    sorted_xp = sorted(data.items(), key=lambda x: x[1], reverse=True)
    lines = []
    for i, (user_id, xp) in enumerate(sorted_xp[:10], start=1):
        member = guild.get_member(int(user_id))
        name = member.display_name if member else "Unknown User"
        lines.append(f"**{i}. {name}** — {xp} XP")
    if not lines:
        lines = ["No data yet!"]
    return f"🏆 **{title} Leaderboard** 🏆\n\n" + "\n".join(lines)

# --- Helper to /remind ---
def parse_time(time_str):
    """Convert time like '10m' or '2h' into seconds."""
    match = re.match(r"^(\d+)([smhd])$", time_str.lower())
    if not match:
        return None

    value, unit = int(match.group(1)), match.group(2)
    if unit == "s":
        return value
    elif unit == "m":
        return value * 60
    elif unit == "h":
        return value * 3600
    elif unit == "d":
        return value * 86400

# --- Slash commands ---
@bot.tree.command(name="leaderboard", description="Show the all-time XP leaderboard.")
async def leaderboard(interaction: discord.Interaction):
    guild_data = get_guild_data(interaction.guild.id)
    msg = format_leaderboard(guild_data["all"], interaction.guild, "All-Time")
    await interaction.response.send_message(msg)

@bot.tree.command(name="lb", description="Show the all-time XP leaderboard.")
async def lb(interaction: discord.Interaction):
    guild_data = get_guild_data(interaction.guild.id)
    msg = format_leaderboard(guild_data["all"], interaction.guild, "All-Time")
    await interaction.response.send_message(msg)

@bot.tree.command(name="weeklylb", description="Show the weekly XP leaderboard.")
async def weekly(interaction: discord.Interaction):
    guild_data = get_guild_data(interaction.guild.id)
    msg = format_leaderboard(guild_data["weekly"], interaction.guild, "Weekly")
    await interaction.response.send_message(msg)

@bot.tree.command(name="dailylb", description="Show the daily XP leaderboard.")
async def daily(interaction: discord.Interaction):
    guild_data = get_guild_data(interaction.guild.id)
    msg = format_leaderboard(guild_data["daily"], interaction.guild, "Daily")
    await interaction.response.send_message(msg)

@bot.tree.command(name="hello", description="Say hello to the bot!")
async def slash_hello(interaction: discord.Interaction):
    await interaction.response.send_message("Why are you saying hello to a bot bro sybau <:Commando:1438271810545127516>")

@bot.tree.command(name="rank", description="Show your current XP in this server.")
async def rank(interaction: discord.Interaction):
    user_id = str(interaction.user.id)
    guild_data = get_guild_data(interaction.guild.id)

    all_xp = guild_data["all"].get(user_id, 0)
    weekly_xp = guild_data["weekly"].get(user_id, 0)
    daily_xp = guild_data["daily"].get(user_id, 0)

    embed = discord.Embed(
        title=f"📊 {interaction.user.display_name}'s XP",
        color=discord.Color.blurple()
    )
    embed.add_field(name="All-Time XP", value=f"{all_xp} XP", inline=False)
    embed.add_field(name="Weekly XP", value=f"{weekly_xp} XP", inline=False)
    embed.add_field(name="Daily XP", value=f"{daily_xp} XP", inline=False)

    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="8ball", description="Ask the magic 8-ball a question!")
async def slash_8ball(interaction: discord.Interaction, question: str):
    response = random.choice(EIGHT_BALL_RESPONSES)
    embed = discord.Embed(
        title="🎱 Magic 8-Ball",
        description=f"**Question:** {question}\n**Answer:** {response}",
        color=discord.Color.blurple()
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="addxp", description="Add XP to a member.")
async def addxp(interaction: discord.Interaction, member: discord.Member, amount: int):
    if amount <= 0:
        await interaction.response.send_message("XP must be positive!", ephemeral=True)
        return
    guild_data = get_guild_data(interaction.guild.id)
    user_id = str(member.id)
    guild_data["all"][user_id] = guild_data["all"].get(user_id, 0) + amount
    guild_data["daily"][user_id] = guild_data["daily"].get(user_id, 0) + amount
    guild_data["weekly"][user_id] = guild_data["weekly"].get(user_id, 0) + amount
    save_xp(xp_data)
    await check_autoroles(member, guild_data)
    await interaction.response.send_message(f"✅ Added {amount} XP to {member.display_name}.")

@bot.tree.command(name="removexp", description="Remove XP from a member.")
async def removexp(interaction: discord.Interaction, member: discord.Member, amount: int):
    if amount <= 0:
        await interaction.response.send_message("XP must be positive!", ephemeral=True)
        return
    guild_data = get_guild_data(interaction.guild.id)
    user_id = str(member.id)
    guild_data["all"][user_id] = max(guild_data["all"].get(user_id, 0) - amount, 0)
    guild_data["daily"][user_id] = max(guild_data["daily"].get(user_id, 0) - amount, 0)
    guild_data["weekly"][user_id] = max(guild_data["weekly"].get(user_id, 0) - amount, 0)
    save_xp(xp_data)
    await check_autoroles(member, guild_data)
    await interaction.response.send_message(f"✅ Removed {amount} XP from {member.display_name}.")

@bot.tree.command(name="serverinfo", description="Get info about this server!")
async def slash_server(interaction: discord.Interaction):
    guild = interaction.guild
    embed = discord.Embed(
        title=f"🏰 {guild.name} Info",
        color=discord.Color.green(),
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=guild.icon.url if guild.icon else "")
    embed.add_field(name="Owner", value=guild.owner.mention, inline=False)
    embed.add_field(name="Members", value=guild.member_count, inline=True)
    embed.add_field(name="Roles", value=len(guild.roles), inline=True)
    embed.add_field(name="Emojis", value=len(guild.emojis), inline=True)
    embed.add_field(name="Boosts", value=guild.premium_subscription_count, inline=True)
    embed.add_field(name="Created On", value=guild.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"), inline=False)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="userinfo", description="Get info about a user!")
async def slash_userinfo(interaction: discord.Interaction, user: discord.Member = None):
    user = user or interaction.user
    embed = discord.Embed(
        title=f"👤 {user.display_name}'s Info",
        color=discord.Color.blue(),
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.avatar.url if user.avatar else "")
    embed.add_field(name="User ID", value=user.id, inline=False)
    embed.add_field(name="Account Created", value=user.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"), inline=False)
    embed.add_field(name="Joined Server", value=user.joined_at.strftime("%Y-%m-%d %H:%M:%S UTC"), inline=False)
    embed.add_field(name="Roles", value=", ".join([role.mention for role in user.roles if role.name != "@everyone"]), inline=False)
    embed.add_field(name="Top Role", value=user.top_role.mention, inline=False)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="search", description="Search the web and get a top result link.")
async def slash_search(interaction: discord.Interaction, query: str):
    encoded_query = urllib.parse.quote(query)
    search_url = f"https://www.google.com/search?q={encoded_query}"
    lucky_url = f"https://www.google.com/search?btnI=I&q={encoded_query}"

    embed = discord.Embed(
        title="🔍 Search Results",
        description=f"**Query:** {query}\n\n[View Search Results]({search_url})\n[Feeling Lucky]({lucky_url})",
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="calc", description="Calculate a math expression (supports + - * / ^ √ and variables).")
async def slash_calc(interaction: discord.Interaction, expression: str):
    user_id = str(interaction.user.id)

    if "=" in expression:
        name, value_expr = [p.strip() for p in expression.split("=", 1)]
        value = safe_eval(value_expr, user_id)
        user_vars.setdefault(user_id, {})[name] = value
        await interaction.response.send_message(f"✅ Set variable **{name} = {value}**")
        return

    try:
        result = safe_eval(expression, user_id)
        await interaction.response.send_message(f"🧮 `{expression}` = **{result}**")
    except Exception as e:
        await interaction.response.send_message(f"❌ Error: {e}")

@bot.tree.command(name="calchelp", description="Shows info about how to use the calculator")
async def slash_calchelp(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🧮 Calculator Help",
        description=(
            "**Here’s what you can do:**\n"
            "• Basic math: `2 + 2`, `10 - 3`, `6 * 7`, `8 / 4`\n"
            "• Powers: `2^3` → 8 or `pow(2, 3)`\n"
            "• Roots: `√9` or `sqrt(16)`\n"
            "• Decimals and fractions: `0.5 * 8`, `3/4 + 1/2`\n"
            "• Variables: `x = 5` then `x * 2`\n"
            "• Functions: `abs(-5)`, `round(3.14)`, etc.\n\n"

            "**Tip:** You can use both prefix and slash commands!\n"
            "Example: `/calc 3^2 + sqrt(16)`"
        ),
        color=discord.Color.green()
    )
    embed.set_footer(text="Your probably kinda friendly CommandoBot calculator 🧠")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="remind", description="Set a reminder (e.g. /remind 10m do homework)")
async def slash_remind(interaction: discord.Interaction, time: str, message: str):
    seconds = parse_time(time)
    if seconds is None:
        await interaction.response.send_message(
            "❌ Invalid time format. Use numbers + s/m/h/d (e.g., `10m`, `2h`).",
            ephemeral=True
        )
        return

    await interaction.response.send_message(
        f"⏰ Okay {interaction.user.mention}, I’ll remind you in {time}: **{message}**"
    )

    start_time = time.perf_counter()
    await asyncio.sleep(seconds)
    end_time = time.perf_counter()

    elapsed = end_time - start_time
    formatted_elapsed = f"{elapsed:.6f}"  # 6 decimal places = microseconds

    try:
        await interaction.user.send(
            f"🔔 Reminder: **{message}** (set {time} ago — actual: {formatted_elapsed} s)"
        )
    except:
        channel = interaction.channel
        await channel.send(
            f"🔔 {interaction.user.mention} Reminder: **{message}** (set {time} ago — actual: {formatted_elapsed} s)"
        )

@bot.tree.command(name="time", description="Show the current time with microsecond precision.")
async def slash_time(interaction: discord.Interaction):
    now = datetime.utcnow()
    formatted_time = now.strftime("%Y-%m-%d %H:%M:%S.%f UTC")

    embed = discord.Embed(
        title="🕒 Current Time",
        description=f"`{formatted_time}`",
        color=discord.Color.blurple()
    )
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="timestamp", description="Generate a Discord timestamp for a given UTC time")
async def slash_timestamp(interaction: discord.Interaction, time_str: str):
    """
    time_str: string in format YYYY-MM-DD HH:MM:SS (UTC)
    """
    try:
        # Parse the provided time string as UTC
        dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
        unix_ts = int(dt.replace(tzinfo=None).timestamp())

        # Example outputs
        embed = discord.Embed(
            title="⏱ Discord Timestamp Generator",
            description=(
                f"**Provided UTC time:** {time_str}\n\n"
                f"**Short time:** `<t:{unix_ts}:t>` → {f'<t:{unix_ts}:t>'}\n"
                f"**Long time:** `<t:{unix_ts}:T>` → {f'<t:{unix_ts}:T>'}\n"
                f"**Short date:** `<t:{unix_ts}:d>` → {f'<t:{unix_ts}:d>'}\n"
                f"**Long date:** `<t:{unix_ts}:D>` → {f'<t:{unix_ts}:D>'}\n"
                f"**Short date+time:** `<t:{unix_ts}:f>` → {f'<t:{unix_ts}:f>'}\n"
                f"**Long date+time:** `<t:{unix_ts}:F>` → {f'<t:{unix_ts}:F>'}\n"
                f"**Relative:** `<t:{unix_ts}:R>` → {f'<t:{unix_ts}:R>'}"
            ),
            color=discord.Color.blurple()
        )

        await interaction.response.send_message(embed=embed)
    except ValueError:
        await interaction.response.send_message(
            "❌ Invalid time format. Use `YYYY-MM-DD HH:MM:SS` in UTC.",
            ephemeral=True
        )

# --- Prefix commands ---
@bot.command(name="leaderboard", help="Show the all-time XP leaderboard.")
async def prefix_leaderboard(ctx):
    guild_data = get_guild_data(ctx.guild.id)
    msg = format_leaderboard(guild_data["all"], ctx.guild, "All-Time")
    await ctx.send(msg)

@bot.command(name="lb", help="Show the all-time XP leaderboard.")
async def prefix_lb(ctx):
    guild_data = get_guild_data(ctx.guild.id)
    msg = format_leaderboard(guild_data["all"], ctx.guild, "All-Time")
    await ctx.send(msg)

@bot.command(name="weeklylb", help="Show the weekly XP leaderboard.")
async def prefix_weekly(ctx):
    guild_data = get_guild_data(ctx.guild.id)
    msg = format_leaderboard(guild_data["weekly"], ctx.guild, "Weekly")
    await ctx.send(msg)

@bot.command(name="dailylb", help="Show the daily XP leaderboard.")
async def prefix_daily(ctx):
    guild_data = get_guild_data(ctx.guild.id)
    msg = format_leaderboard(guild_data["daily"], ctx.guild, "Daily")
    await ctx.send(msg)

@bot.command(name="hello", help="Say hello to the bot.")
async def prefix_hello(ctx):
    await ctx.send("Why are you saying hello to a bot bro sybau <:Commando:1438271810545127516>")

@bot.command(name="rank", help="Show your current XP in this server.")
async def prefix_rank(ctx):
    user_id = str(ctx.author.id)
    guild_data = get_guild_data(ctx.guild.id)

    all_xp = guild_data["all"].get(user_id, 0)
    weekly_xp = guild_data["weekly"].get(user_id, 0)
    daily_xp = guild_data["daily"].get(user_id, 0)

    embed = discord.Embed(
        title=f"📊 {ctx.author.display_name}'s XP",
        color=discord.Color.blurple()
    )
    embed.add_field(name="All-Time XP", value=f"{all_xp} XP", inline=False)
    embed.add_field(name="Weekly XP", value=f"{weekly_xp} XP", inline=False)
    embed.add_field(name="Daily XP", value=f"{daily_xp} XP", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="addxp", help="Add XP to a member.")
async def prefix_addxp(ctx, member: discord.Member, amount: int):
    if amount <= 0:
        await ctx.send("XP amount must be positive!")
        return
    guild_data = get_guild_data(ctx.guild.id)
    user_id = str(member.id)
    guild_data["all"][user_id] = guild_data["all"].get(user_id, 0) + amount
    guild_data["daily"][user_id] = guild_data["daily"].get(user_id, 0) + amount
    guild_data["weekly"][user_id] = guild_data["weekly"].get(user_id, 0) + amount
    save_xp(xp_data)
    await check_autoroles(member, guild_data)
    await ctx.send(f"✅ Added {amount} XP to {member.display_name}.")

@bot.command(name="removexp", help="Remove XP from a member.")
async def prefix_removexp(ctx, member: discord.Member, amount: int):
    if amount <= 0:
        await ctx.send("XP amount must be positive!")
        return
    guild_data = get_guild_data(ctx.guild.id)
    user_id = str(member.id)
    guild_data["all"][user_id] = max(guild_data["all"].get(user_id, 0) - amount, 0)
    guild_data["daily"][user_id] = max(guild_data["daily"].get(user_id, 0) - amount, 0)
    guild_data["weekly"][user_id] = max(guild_data["weekly"].get(user_id, 0) - amount, 0)
    save_xp(xp_data)
    await check_autoroles(member, guild_data)
    await ctx.send(f"✅ Removed {amount} XP from {member.display_name}.")

@bot.command(name="8ball", help="Ask the magic 8-ball a question!")
async def prefix_8ball(ctx, *, question: str):
    q_lower = question.lower()
    if "say no" in q_lower:
        response = "No"
    elif "say yes" in q_lower:
        response = "Yes"
    else:
        response = random.choice(EIGHT_BALL_RESPONSES)

    embed = discord.Embed(
        title="🎱 Magic 8-Ball",
        description=f"**Question:** {question}\n**Answer:** {response}",
        color=discord.Color.blurple()
    )
    await ctx.send(embed=embed)

@bot.command(name="serverinfo", help="Get info about this server!")
async def prefix_server(ctx):
    guild = ctx.guild
    embed = discord.Embed(
        title=f"🏰 {guild.name} Info",
        color=discord.Color.green(),
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=guild.icon.url if guild.icon else "")
    embed.add_field(name="Owner", value=guild.owner.mention, inline=False)
    embed.add_field(name="Members", value=guild.member_count, inline=True)
    embed.add_field(name="Roles", value=len(guild.roles), inline=True)
    embed.add_field(name="Emojis", value=len(guild.emojis), inline=True)
    embed.add_field(name="Boosts", value=guild.premium_subscription_count, inline=True)
    embed.add_field(name="Created On", value=guild.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"), inline=False)
    await ctx.send(embed=embed)

@bot.command(name="userinfo", help="Get info about a user!")
async def prefix_userinfo(ctx, user: discord.Member = None):
    user = user or ctx.author
    embed = discord.Embed(
        title=f"👤 {user.display_name}'s Info",
        color=discord.Color.blue(),
        timestamp=datetime.utcnow()
    )
    embed.set_thumbnail(url=user.avatar.url if user.avatar else "")
    embed.add_field(name="User ID", value=user.id, inline=False)
    embed.add_field(name="Account Created", value=user.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"), inline=False)
    embed.add_field(name="Joined Server", value=user.joined_at.strftime("%Y-%m-%d %H:%M:%S UTC"), inline=False)
    embed.add_field(name="Roles", value=", ".join([role.mention for role in user.roles if role.name != "@everyone"]), inline=False)
    embed.add_field(name="Top Role", value=user.top_role.mention, inline=False)
    await ctx.send(embed=embed)

@bot.command(name="search", help="Search the web and get the top result link.")
async def prefix_search(ctx, *, query: str):
    encoded_query = urllib.parse.quote(query)
    search_url = f"https://www.google.com/search?q={encoded_query}"
    lucky_url = f"https://www.google.com/search?btnI=I&q={encoded_query}"  # "I'm Feeling Lucky"

    embed = discord.Embed(
        title="🔍 Search Results",
        description=f"**Query:** {query}\n\n[View Search Results]({search_url})\n[Feeling Lucky]({lucky_url})",
        color=discord.Color.green()
    )
    await ctx.send(embed=embed)

@bot.command(name="calc", help="Calculate an expression. Supports + - * / ^ √ and variables.")
async def prefix_calc(ctx, *, expression: str):
    user_id = str(ctx.author.id)

    # Variable assignment (like x = 5)
    if "=" in expression:
        name, value_expr = [p.strip() for p in expression.split("=", 1)]
        value = safe_eval(value_expr, user_id)
        user_vars.setdefault(user_id, {})[name] = value
        await ctx.send(f"✅ Set variable **{name} = {value}**")
        return

    try:
        result = safe_eval(expression, user_id)
        await ctx.send(f"🧮 `{expression}` = **{result}**")
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@bot.command(name="calchelp", help="Shows info about how to use the calculator")
async def prefix_calchelp(ctx):
    embed = discord.Embed(
        title="🧮 Calculator Help",
        description=(
            "**Here’s what you can do:**\n"
            "• Basic math: `2 + 2`, `10 - 3`, `6 * 7`, `8 / 4`\n"
            "• Powers: `2^3` → 8 or `pow(2, 3)`\n"
            "• Roots: `√9` or `sqrt(16)`\n"
            "• Decimals and fractions: `0.5 * 8`, `3/4 + 1/2`\n"
            "• Variables: `x = 5` then `x * 2`\n"
            "• Functions: `abs(-5)`, `round(3.14)`, etc.\n\n"
            "**Tip:** You can use both prefix and slash commands!\n"
            "Example: `^calc 3^2 + sqrt(16)`"
        ),
        color=discord.Color.green()
    )
    embed.set_footer(text="Your probably kinda friendly CommandoBot calculator 🧠")
    await ctx.send(embed=embed)

@bot.command(name="remind", help="Set a reminder — e.g., ^remind 10m take out pizza")
async def prefix_remind(ctx, time: str, *, message: str):
    seconds = parse_time(time)
    if seconds is None:
        await ctx.send("❌ Invalid time format. Use numbers + s/m/h/d (e.g., `10m`, `2h`).")
        return

    await ctx.send(f"⏰ Okay {ctx.author.mention}, I’ll remind you in {time}: **{message}**")

    start_time = time.perf_counter()
    await asyncio.sleep(seconds)
    end_time = time.perf_counter()

    elapsed = end_time - start_time
    formatted_elapsed = f"{elapsed:.6f}"

    try:
        await ctx.author.send(
            f"🔔 Reminder: **{message}** (set {time} ago — actual: {formatted_elapsed} s)"
        )
    except:
        await ctx.send(
            f"🔔 {ctx.author.mention} Reminder: **{message}** (set {time} ago — actual: {formatted_elapsed} s)"
        )

@bot.command(name="time", help="Show the current time with microsecond precision.")
async def prefix_time(ctx):
    now = datetime.utcnow()
    formatted_time = now.strftime("%Y-%m-%d %H:%M:%S.%f UTC")

    embed = discord.Embed(
        title="🕒 Current Time",
        description=f"`{formatted_time}`",
        color=discord.Color.blurple()
    )
    await ctx.send(embed=embed)

@bot.command(name="timestamp", help="Generate a Discord timestamp for a given UTC time")
async def prefix_timestamp(ctx, *, time_str: str):
    try:
        dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
        unix_ts = int(dt.replace(tzinfo=None).timestamp())

        embed = discord.Embed(
            title="⏱ Discord Timestamp Generator",
            description=(
                f"**Provided UTC time:** {time_str}\n\n"
                f"**Short time:** `<t:{unix_ts}:t>` → {f'<t:{unix_ts}:t>'}\n"
                f"**Long time:** `<t:{unix_ts}:T>` → {f'<t:{unix_ts}:T>'}\n"
                f"**Short date:** `<t:{unix_ts}:d>` → {f'<t:{unix_ts}:d>'}\n"
                f"**Long date:** `<t:{unix_ts}:D>` → {f'<t:{unix_ts}:D>'}\n"
                f"**Short date+time:** `<t:{unix_ts}:f>` → {f'<t:{unix_ts}:f>'}\n"
                f"**Long date+time:** `<t:{unix_ts}:F>` → {f'<t:{unix_ts}:F>'}\n"
                f"**Relative:** `<t:{unix_ts}:R>` → {f'<t:{unix_ts}:R>'}"
            ),
            color=discord.Color.blurple()
        )
        await ctx.send(embed=embed)
    except ValueError:
        await ctx.send("❌ Invalid time format. Use `YYYY-MM-DD HH:MM:SS` in UTC.")

# --- 8-Ball responses ---
EIGHT_BALL_RESPONSES = [
    "It is certain.",
    "It is decidedly so.",
    "Without a doubt.",
    "Yes – definitely.",
    "You may rely on it.",
    "As I see it, yes.",
    "Most likely.",
    "Outlook good.",
    "Yes.",
    "Signs point to yes.",
    "Reply hazy, try again.",
    "Ask again later.",
    "Better not tell you now.",
    "Cannot predict now.",
    "Concentrate and ask again.",
    "Don't count on it.",
    "My reply is no.",
    "My sources say no.",
    "Outlook not so good.",
    "Very doubtful."
    "no",
    "yes"
]

# --- Prank .ban command ---
def fake_code(length=8):
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))

@bot.command(name=".ban", help="Prank ban command — fake ban message for fun.")
async def fake_ban(ctx, member: discord.Member = None, *, reason: str = "No reason provided"):
    if not member:
        await ctx.send("Usage: `^.ban @user [reason]`")
        return
    if member.bot:
        await ctx.send("Bots cannot be banned — they would just laugh at you 😎")
        return

    fake_case_id = f"cmdr411-{fake_code(4)}-{fake_code(4)}"
    embed = discord.Embed(
        title="⚠️ User Banned",
        color=discord.Color.dark_red(),
        description=(
            f"A permanent ban has been issued.\n\n"
            f"### 👤 Target\n"
            f"> {member.mention} ({member.id})\n\n"
            f"### 🛡️ Moderator\n"
            f"> {ctx.author.mention}\n\n"
            f"### ⏱️ Duration\n"
            f"> Permanent\n\n"
            f"### 📄 Reason\n"
            f"> {reason}\n\n"
            f"### 📁 Case ID\n"
            f"> **{fake_case_id}**\n\n"
            f"> *Enforcement executed successfully.*"
        )
    )
    embed.set_footer(text="Simulated moderation action — this is a prank. No actual ban occurred.")
    embed.timestamp = discord.utils.utcnow()

    await ctx.send(content=f"{member.mention}", embed=embed)


# --- Run bot ---
bot.run(TOKEN)