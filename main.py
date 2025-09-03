import discord
from discord.ext import commands, tasks
import logging
from dotenv import load_dotenv
import os
import aiohttp
import asyncio
from bs4 import BeautifulSoup
import json
from datetime import datetime
import random

load_dotenv()
token = os.getenv('DISCORD_TOKEN')

# Logging setup
handler = logging.FileHandler(filename='discord.log', encoding='utf-8', mode='w')

# Bot intents
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix='!', intents=intents)


class MatchaMonitor:
    def __init__(self, bot):
        self.bot = bot
        self.session = None
        self.stock_data_file = 'matcha_stock_data.json'
        self.notification_channel_id = None  # Set this to your desired channel ID

        # Specific products to monitor - Add your desired products here
        self.tracked_products = [
            {
                'name': 'Kiwami Choan (20g)',
                'url': 'https://www.marukyu-koyamaen.co.jp/english/shop/products/1g36020c1',
                'sku': '1G36020C1',
                'category': 'Principal'
            },
            # Add more products here following the same format
            # Example:
            # {
            #     'name': 'Tenju (20g)',
            #     'url': 'https://www.marukyu-koyamaen.co.jp/english/shop/products/1111020c1',
            #     'sku': '1111020C1',
            #     'category': 'Principal'
            # },
        ]

        # Load previous stock data
        self.monitored_products = {}
        self.load_stock_data()

        # Headers to avoid being blocked
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
        }

    async def create_session(self):
        """Create aiohttp session with proper settings"""
        if not self.session:
            timeout = aiohttp.ClientTimeout(total=30)
            self.session = aiohttp.ClientSession(
                headers=self.headers,
                timeout=timeout
            )

    async def close_session(self):
        """Close aiohttp session"""
        if self.session:
            await self.session.close()
            self.session = None

    def load_stock_data(self):
        """Load previous stock data from file"""
        try:
            with open(self.stock_data_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                self.monitored_products = data.get('products', {})
        except FileNotFoundError:
            self.monitored_products = {}
        except Exception as e:
            print(f"Error loading stock data: {e}")
            self.monitored_products = {}

    def save_stock_data(self):
        """Save current stock data to file"""
        try:
            data = {
                'products': self.monitored_products,
                'last_updated': datetime.now().isoformat()
            }
            with open(self.stock_data_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Error saving stock data: {e}")

    async def fetch_product_page(self, url, retries=3):
        """Fetch a product page with retry logic"""
        await self.create_session()

        for attempt in range(retries):
            try:
                # Add random delay to avoid being blocked
                await asyncio.sleep(random.uniform(3, 7))

                async with self.session.get(url) as response:
                    if response.status == 200:
                        content = await response.text()
                        return content
                    elif response.status == 404:
                        print(f"Product not found (404): {url}")
                        return None
                    else:
                        print(f"HTTP {response.status} for {url}")

            except Exception as e:
                print(f"Attempt {attempt + 1} failed for {url}: {e}")
                if attempt == retries - 1:
                    return None
                await asyncio.sleep(random.uniform(10, 15))

        return None

    def parse_product_details(self, html_content, product_info):
        """Parse product page to extract stock status and details"""
        soup = BeautifulSoup(html_content, 'html.parser')

        # Get page text for analysis
        page_text = soup.get_text().lower()

        # Specific stock status phrases from Marukyu Koyamaen
        out_of_stock_phrases = [
            "this product is currently out of stock and unavailable",
            "currently out of stock",
            "out of stock and unavailable",
            "sold out",
            "unavailable",
            "品切れ中",  # Japanese: out of stock
            "在庫切れ"  # Japanese: stock out
        ]

        # Check if product is out of stock
        is_out_of_stock = any(phrase in page_text for phrase in out_of_stock_phrases)

        # Look for purchase/cart buttons
        cart_button = soup.find(['button', 'input'], string=lambda text: text and any(
            word in text.lower() for word in ['cart', 'buy', 'purchase', 'add']))
        submit_button = soup.find(['button', 'input'], attrs={'type': 'submit'})

        # Extract price if available
        price_text = None
        price_elements = soup.find_all(string=lambda text: text and '¥' in text)
        if price_elements:
            for price_elem in price_elements:
                if '¥' in price_elem and any(char.isdigit() for char in price_elem):
                    price_text = price_elem.strip()
                    break

        # Extract SKU if visible on page
        sku = product_info.get('sku', '')
        sku_element = soup.find(string=lambda text: text and sku in text) if sku else None

        # Determine stock status
        if is_out_of_stock:
            stock_status = 'out_of_stock'
        elif cart_button or submit_button:
            stock_status = 'in_stock'
        else:
            # If no clear indicators, assume in stock if no out of stock message
            stock_status = 'in_stock' if not is_out_of_stock else 'unknown'

        return {
            'stock_status': stock_status,
            'price': price_text,
            'last_checked': datetime.now().isoformat(),
            'page_accessible': True
        }

    async def check_product_stock(self, product_info):
        """Check stock status of a specific product"""
        url = product_info['url']
        html_content = await self.fetch_product_page(url)

        if not html_content:
            return {
                'stock_status': 'unknown',
                'price': None,
                'last_checked': datetime.now().isoformat(),
                'page_accessible': False
            }

        return self.parse_product_details(html_content, product_info)

    async def monitor_products(self):
        """Main monitoring function for tracked products"""
        print(f"Starting monitoring of {len(self.tracked_products)} specific matcha products...")

        restock_notifications = []

        for product_info in self.tracked_products:
            try:
                print(f"Checking {product_info['name']}...")

                # Get current stock status
                current_data = await self.check_product_stock(product_info)
                current_stock = current_data['stock_status']

                # Get previous stock status
                product_key = product_info['url']
                previous_data = self.monitored_products.get(product_key, {})
                previous_stock = previous_data.get('stock_status', 'unknown')

                # Update product data
                updated_product = {
                    **product_info,
                    **current_data
                }

                # Check for restock (was out of stock, now in stock)
                if (previous_stock == 'out_of_stock' and
                        current_stock == 'in_stock'):
                    restock_notifications.append(updated_product)
                    print(f"🎉 RESTOCK DETECTED: {product_info['name']}")

                # Store updated data
                self.monitored_products[product_key] = updated_product

                print(f"✓ {product_info['name']}: {current_stock} (was: {previous_stock})")

            except Exception as e:
                print(f"❌ Error checking {product_info['name']}: {e}")
                # Store error info
                self.monitored_products[product_info['url']] = {
                    **product_info,
                    'stock_status': 'error',
                    'last_checked': datetime.now().isoformat(),
                    'error': str(e)
                }

        # Send notifications for restocks
        if restock_notifications:
            await self.send_restock_notifications(restock_notifications)

        # Save updated stock data
        self.save_stock_data()

        print(
            f"Monitoring complete. Checked {len(self.tracked_products)} products, {len(restock_notifications)} restocks detected.")

    async def send_restock_notifications(self, restocked_products):
        """Send Discord notifications for restocked products"""
        if not self.notification_channel_id:
            print("⚠️ No notification channel set! Use !setchannel command.")
            return

        channel = self.bot.get_channel(self.notification_channel_id)
        if not channel:
            print(f"❌ Could not find channel {self.notification_channel_id}")
            return

        for product in restocked_products:
            embed = discord.Embed(
                title="🍵 MATCHA RESTOCK ALERT! 🍵",
                description=f"**{product['name']}** is back in stock!",
                color=0x00ff00,
                timestamp=datetime.now()
            )

            embed.add_field(
                name="🏷️ Category",
                value=product.get('category', 'Unknown'),
                inline=True
            )

            if product.get('price'):
                embed.add_field(
                    name="💰 Price",
                    value=product['price'],
                    inline=True
                )

            if product.get('sku'):
                embed.add_field(
                    name="🔢 SKU",
                    value=product['sku'],
                    inline=True
                )

            embed.add_field(
                name="🛒 Purchase Link",
                value=f"[Buy Now]({product['url']})",
                inline=False
            )

            embed.set_footer(text="Marukyu Koyamaen • Act fast - limited quantities!")
            embed.set_thumbnail(url="https://cdn-icons-png.flaticon.com/512/2738/2738615.png")  # Matcha icon

            try:
                await channel.send("@here", embed=embed)  # @here for immediate notification
                print(f"📤 Sent notification for {product['name']}")
            except Exception as e:
                print(f"❌ Failed to send notification: {e}")

    def add_product(self, name, url, sku=None, category="Unknown"):
        """Add a new product to track"""
        new_product = {
            'name': name,
            'url': url,
            'sku': sku or '',
            'category': category
        }

        # Check if product already exists
        if not any(p['url'] == url for p in self.tracked_products):
            self.tracked_products.append(new_product)
            return True
        return False

    def remove_product(self, url):
        """Remove a product from tracking"""
        self.tracked_products = [p for p in self.tracked_products if p['url'] != url]
        if url in self.monitored_products:
            del self.monitored_products[url]


# Initialize monitor
monitor = MatchaMonitor(bot)


@bot.event
async def on_ready():
    print(f"🤖 {bot.user.name} is ready to monitor matcha!")
    print(f"📊 Tracking {len(monitor.tracked_products)} products")
    # Start the monitoring task
    if not monitor_task.is_running():
        monitor_task.start()


@bot.command(name='setchannel')
async def set_notification_channel(ctx):
    """Set the current channel as the notification channel"""
    monitor.notification_channel_id = ctx.channel.id
    embed = discord.Embed(
        title="✅ Channel Set",
        description=f"Restock notifications will be sent to {ctx.channel.mention}",
        color=0x00ff00
    )
    await ctx.send(embed=embed)


@bot.command(name='addproduct')
async def add_product_command(ctx, url: str, *, name: str):
    """Add a new product to monitor. Usage: !addproduct <url> <product name>"""
    if 'marukyu-koyamaen.co.jp' not in url:
        await ctx.send("❌ Please provide a valid Marukyu Koyamaen product URL")
        return

    success = monitor.add_product(name, url)
    if success:
        embed = discord.Embed(
            title="✅ Product Added",
            description=f"Now monitoring: **{name}**",
            color=0x00ff00
        )
        embed.add_field(name="URL", value=url, inline=False)
        await ctx.send(embed=embed)
    else:
        await ctx.send("⚠️ This product is already being monitored")


@bot.command(name='removeproduct')
async def remove_product_command(ctx, *, name_or_url: str):
    """Remove a product from monitoring"""
    # Find product by name or URL
    product_to_remove = None
    for product in monitor.tracked_products:
        if name_or_url.lower() in product['name'].lower() or name_or_url == product['url']:
            product_to_remove = product
            break

    if product_to_remove:
        monitor.remove_product(product_to_remove['url'])
        await ctx.send(f"✅ Removed **{product_to_remove['name']}** from monitoring")
    else:
        await ctx.send("❌ Product not found")


@bot.command(name='checkstock')
async def manual_stock_check(ctx):
    """Manually trigger a stock check"""
    embed = discord.Embed(
        title="🔍 Starting Manual Stock Check",
        description=f"Checking {len(monitor.tracked_products)} products...",
        color=0x0099ff
    )
    message = await ctx.send(embed=embed)

    await monitor.monitor_products()

    embed.title = "✅ Stock Check Complete"
    embed.description = "All products have been checked!"
    embed.color = 0x00ff00
    await message.edit(embed=embed)


@bot.command(name='liststocks')
async def list_current_stocks(ctx):
    """List current stock status of all monitored products"""
    if not monitor.tracked_products:
        await ctx.send("📭 No products are being monitored. Use `!addproduct` to add some!")
        return

    embed = discord.Embed(
        title="📊 Current Stock Status",
        color=0x0099ff,
        timestamp=datetime.now()
    )

    for i, product in enumerate(monitor.tracked_products):
        if i >= 10:  # Discord embed field limit
            break

        url = product['url']
        stock_data = monitor.monitored_products.get(url, {})
        stock_status = stock_data.get('stock_status', 'not_checked')

        status_emoji = {
            'in_stock': '✅',
            'out_of_stock': '❌',
            'unknown': '❓',
            'error': '🔥',
            'not_checked': '⏳'
        }.get(stock_status, '❓')

        price = stock_data.get('price', 'N/A')
        last_checked = stock_data.get('last_checked', 'Never')

        if last_checked != 'Never':
            try:
                last_checked_dt = datetime.fromisoformat(last_checked.replace('Z', '+00:00'))
                last_checked = last_checked_dt.strftime('%m/%d %H:%M')
            except:
                pass

        field_value = f"Status: **{stock_status.replace('_', ' ').title()}**\n"
        if price != 'N/A':
            field_value += f"Price: {price}\n"
        field_value += f"Last checked: {last_checked}"

        embed.add_field(
            name=f"{status_emoji} {product['name']}",
            value=field_value,
            inline=False
        )

    if len(monitor.tracked_products) > 10:
        embed.set_footer(text=f"Showing first 10 of {len(monitor.tracked_products)} products")

    await ctx.send(embed=embed)


@bot.command(name='products')
async def list_tracked_products(ctx):
    """List all products being tracked"""
    if not monitor.tracked_products:
        await ctx.send("📭 No products are being monitored.")
        return

    embed = discord.Embed(
        title="📋 Tracked Products",
        color=0x0099ff
    )

    for i, product in enumerate(monitor.tracked_products, 1):
        embed.add_field(
            name=f"{i}. {product['name']}",
            value=f"Category: {product['category']}\nSKU: {product.get('sku', 'N/A')}",
            inline=False
        )

    await ctx.send(embed=embed)


@tasks.loop(minutes=10)  # Check every 10 minutes
async def monitor_task():
    """Background task to monitor products"""
    try:
        await monitor.monitor_products()
    except Exception as e:
        print(f"❌ Error in monitoring task: {e}")


@monitor_task.before_loop
async def before_monitor_task():
    """Wait for bot to be ready before starting monitoring"""
    await bot.wait_until_ready()


@bot.event
async def on_shutdown():
    """Clean up when bot shuts down"""
    await monitor.close_session()


# Run the bot
if __name__ == "__main__":
    try:
        bot.run(token, log_handler=handler, log_level=logging.DEBUG)
    except KeyboardInterrupt:
        print("🛑 Bot stopped by user")
    finally:
        # Clean up
        asyncio.run(monitor.close_session())
