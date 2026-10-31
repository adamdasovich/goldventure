"""
Kitco Metals Price Scraper
Scrapes current precious metals spot prices from Kitco.com
Supports Gold, Silver, Platinum, and Palladium
"""

import re
import requests
from bs4 import BeautifulSoup
from decimal import Decimal, InvalidOperation
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import logging

logger = logging.getLogger(__name__)

# One Kitco grid row, with its cells concatenated by get_text(), has the
# positional shape
#     {Bid}{Ask}{Change}{Pct}%{Low}{High}
# with no separators. Bid / Ask / Low / High / Pct carry two decimals,
# Change three (and is absent for rhodium). Direction was once only a CSS
# class on the change cells (changeUp / changeDown / changeNeutral); since
# 2026-10-30 a down day's Change and Pct also carry their sign in the text.
# A sign may be ASCII, the typographic minus (U+2212) or an en dash.
SIGN_RE = r'[+\-−–]?'
PRICE_RE = r'\d{1,3}(?:,\d{3})*\.\d{2}'
CHANGE_RE = r'\d{1,3}(?:,\d{3})*\.\d{3}'
SIGNED_PRICE_RE = SIGN_RE + PRICE_RE
SIGNED_CHANGE_RE = SIGN_RE + CHANGE_RE
# Mobile row text: "Gold3,874.40-146.100 (-3.63%)" (2026) or the older
# "Gold4364.5033.10(0.76%)"; the bid is the first two-decimal number.
MOBILE_ROW_RE = re.compile(
    r'(\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2})\s*'
    r'(' + SIGN_RE + r'\d[\d,]*\.\d+)?\s*'
    r'\(\s*(' + SIGN_RE + r'\d[\d,]*\.\d+)\s*%\s*\)'
)
MOBILE_BID_RE = re.compile(r'\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2}')

# A spot metal does not move this much in a day. A larger value is a parse
# error (on 2026-10-30 the dollar change landed in the percent column and
# the homepage showed gold down 143%) and is zeroed and logged, not stored.
MAX_DAY_PERCENT = Decimal('30')
# Change and percent must agree: change / (bid - change) is the percent
# Kitco prints, to rounding. A wider gap means a field was misread.
PERCENT_TOLERANCE = Decimal('0.5')

_NUMBER_TRANSLATION = str.maketrans({'−': '-', '–': '-', '+': '', ',': ''})


def _dec(s: str) -> Decimal:
    """Decimal from Kitco's text: thousands commas, any sign character."""
    return Decimal(s.translate(_NUMBER_TRANSLATION))


def _apply_direction(amount: Decimal, percent: Decimal, is_down: bool) -> Tuple[Decimal, Decimal]:
    """
    Flip unsigned magnitudes negative on a 'down' row. A value that already
    carries its sign in the text is left alone, so it is never negated twice.
    """
    if is_down:
        if amount > 0:
            amount = -amount
        if percent > 0:
            percent = -percent
    return amount, percent


def _sane_change(amount: Decimal, percent: Decimal, bid: Optional[Decimal], label: str) -> Tuple[Decimal, Decimal]:
    """
    Return (amount, percent) if they describe a plausible day's move for a
    spot price at `bid`, else (0, 0) with a warning. Zero is what the row
    stores when Kitco prints no change, and it is the reading every
    consumer already handles; a misread field is not.
    """
    if abs(percent) > MAX_DAY_PERCENT or (bid and abs(amount) >= bid):
        logger.warning(f"{label}: implausible change {amount} ({percent}%) at bid {bid}; storing 0")
        return Decimal('0'), Decimal('0')
    if amount == 0 and percent != 0:
        # A change of 0.000 cannot move the price by a hundredth of a
        # percent; the percent cell was read from something else.
        logger.warning(f"{label}: percent {percent}% with no dollar change at bid {bid}; storing 0")
        return Decimal('0'), Decimal('0')
    if amount and bid:
        previous = bid - amount
        if previous > 0:
            implied = amount / previous * 100
            if abs(implied - percent) > PERCENT_TOLERANCE:
                logger.warning(
                    f"{label}: change {amount} at bid {bid} implies {implied:.2f}%, "
                    f"page says {percent}%; storing 0"
                )
                return Decimal('0'), Decimal('0')
    return amount, percent


class KitcoScraper:
    """
    Scrapes precious metals prices from Kitco.com

    Usage:
        scraper = KitcoScraper()
        prices = scraper.scrape_all_prices()
        scraper.save_to_database(prices)
    """

    BASE_URL = "https://www.kitco.com/price/precious-metals"

    METAL_MAPPING = {
        'gold': 'XAU',
        'silver': 'XAG',
        'platinum': 'XPT',
        'palladium': 'XPD',
    }

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
        })

    def _parse_price(self, price_str: str) -> Optional[Decimal]:
        """Parse price string to Decimal, handling commas and currency symbols"""
        if not price_str:
            return None
        try:
            # Remove currency symbols, commas, and whitespace
            cleaned = re.sub(r'[,$\s]', '', price_str)
            return Decimal(cleaned)
        except Exception as e:
            logger.warning(f"Failed to parse price '{price_str}': {e}")
            return None

    def scrape_all_prices(self) -> List[Dict]:
        """
        Scrape current prices for all precious metals from Kitco

        Returns:
            List of dicts with keys: metal, bid_price, ask_price, change_amount, change_percent
        """
        try:
            response = self.session.get(self.BASE_URL, timeout=30)
            response.raise_for_status()

            soup = BeautifulSoup(response.text, 'html.parser')
            prices = []

            # Find price tables/sections
            # Kitco typically uses tables or divs with metal names
            for metal_name, symbol in self.METAL_MAPPING.items():
                try:
                    price_data = self._extract_metal_price(soup, metal_name, symbol)
                    if price_data:
                        prices.append(price_data)
                except Exception as e:
                    logger.error(f"Error extracting {metal_name} price: {e}")

            return prices

        except requests.RequestException as e:
            logger.error(f"Failed to fetch Kitco page: {e}")
            return []

    def _extract_metal_price(self, soup: BeautifulSoup, metal_name: str, symbol: str) -> Optional[Dict]:
        """
        Extract price data for a specific metal from the parsed HTML

        Kitco's current structure uses BidAskGrid divs with class like 'BidAskGrid_gridifier__l1T1o'
        Format: "GoldDec 30, 202511:364,366.104,368.1034.7000.80%4,323.804,404.70"
        Structure: Metal | Date | Time | Bid | Ask | Change | Percent | Low | High
        """
        price_data = {
            'metal': symbol,
            'metal_name': metal_name.capitalize(),
            'bid_price': None,
            'ask_price': None,
            'change_amount': Decimal('0'),
            'change_percent': Decimal('0'),
            'high_price': None,
            'low_price': None,
        }

        # Method 1: Look for BidAskGrid_gridifier divs (current Kitco structure as of 2025)
        grid_divs = soup.find_all('div', class_=lambda c: c and 'BidAskGrid_gridifier' in str(c))

        for div in grid_divs:
            text = div.get_text()
            # Skip the header row
            if 'DateTime' in text or 'Bid' in text:
                continue

            # Check if this div contains our metal
            if text.lower().startswith(metal_name.lower()):
                # Format is like:
                # "GoldDec 30, 202511:374,364.004,366.0032.6000.75%4,323.804,404.70"
                # Structure: Metal + Date + Time + Bid + Ask + Change + Percent + Low + High

                # Remove the metal name, date and time portion first
                # Time is in format HH:MM (11:37) which gets concatenated with bid price
                # We need to split after the time pattern
                time_match = re.search(r'\d{2}:\d{2}', text)
                if time_match:
                    # Get everything after the time
                    price_text = text[time_match.end():]
                else:
                    price_text = text

                # Positional read (shapes and regexes at module level): bid
                # and ask are the first two prices before the single '%',
                # then the three-decimal change (optional) and the percent,
                # both matched at the start of what remains so a misread
                # cannot land the dollar change in the percent column.
                left, _, right = price_text.partition('%')

                left_prices = list(re.finditer(PRICE_RE, left))
                if len(left_prices) >= 2:
                    price_data['bid_price'] = _dec(left_prices[0].group())
                    price_data['ask_price'] = _dec(left_prices[1].group())

                    tail = left[left_prices[1].end():]
                    amount = Decimal('0')
                    percent = Decimal('0')
                    change_m = re.match(SIGNED_CHANGE_RE, tail)
                    if change_m:
                        amount = _dec(change_m.group())
                        tail = tail[change_m.end():]
                    pct_m = re.match(SIGNED_PRICE_RE, tail)
                    if pct_m and not tail[pct_m.end():].strip():
                        percent = _dec(pct_m.group())
                    elif tail.strip():
                        # Either nothing matched, or something is left after
                        # the percent: a two-decimal change cell reads as the
                        # percent and leaves the real percent behind.
                        logger.warning(f"{metal_name}: unrecognised change cells {tail!r}; storing 0")
                        amount = Decimal('0')
                        percent = Decimal('0')

                    # The changeDown class is the only sign on a pre-2026-10-30
                    # row. Substring-match the rendered HTML: the class appears
                    # only on this metal's change cells, and it sidesteps BS4's
                    # version-dependent class_ filter behaviour.
                    amount, percent = _apply_direction(amount, percent, 'changeDown' in str(div))
                    price_data['change_amount'], price_data['change_percent'] = _sane_change(
                        amount, percent, price_data['bid_price'], metal_name)

                    # Low / High are the first two prices after '%'.
                    right_prices = re.findall(PRICE_RE, right)
                    if len(right_prices) >= 2:
                        price_data['low_price'] = _dec(right_prices[0])
                        price_data['high_price'] = _dec(right_prices[1])

                break

        # Method 2: Fallback to the mobile grid (BidAskGridMobile_rowGrid
        # today, BidAskGridMobile_gridder on older builds). Its row text is
        # "Gold3,874.40-146.100 (-3.63%)" and carries no ask, low or high.
        if not price_data['bid_price']:
            mobile_divs = soup.find_all(
                'div',
                class_=lambda c: c and ('BidAskGridMobile_rowGrid' in str(c)
                                        or 'BidAskGridMobile_gridder' in str(c)),
            )

            for div in mobile_divs:
                text = div.get_text()
                if not text.lower().startswith(metal_name.lower()):
                    continue
                rest = text[len(metal_name):]
                try:
                    row_m = MOBILE_ROW_RE.search(rest)
                    if row_m:
                        price_data['bid_price'] = _dec(row_m.group(1))
                        amount = _dec(row_m.group(2)) if row_m.group(2) else Decimal('0')
                        percent = _dec(row_m.group(3))
                        amount, percent = _apply_direction(amount, percent, 'changeDown' in str(div))
                        price_data['change_amount'], price_data['change_percent'] = _sane_change(
                            amount, percent, price_data['bid_price'], metal_name)
                    else:
                        bid_m = MOBILE_BID_RE.search(rest)
                        if bid_m:
                            price_data['bid_price'] = _dec(bid_m.group())
                    if price_data['bid_price']:
                        price_data['ask_price'] = price_data['bid_price'] * Decimal('1.0005')
                except (ValueError, TypeError, InvalidOperation) as e:
                    logger.warning(f"{metal_name}: mobile row {rest!r} did not parse: {e}")
                break

        # Method 3: Search all text for price patterns near metal names
        if not price_data['bid_price']:
            text = soup.get_text()
            pattern = rf'{metal_name}[^\d]*(\d{{1,3}}(?:,\d{{3}})*\.\d{{2}})[^\d]*(\d{{1,3}}(?:,\d{{3}})*\.\d{{2}})'
            match = re.search(pattern, text, re.I)
            if match:
                price_data['bid_price'] = self._parse_price(match.group(1))
                price_data['ask_price'] = self._parse_price(match.group(2))

        # Validate we have minimum required data
        if price_data['bid_price'] and price_data['bid_price'] > 0:
            # If no ask price, estimate from bid
            if not price_data['ask_price']:
                spread_multiplier = Decimal('1.0005')
                price_data['ask_price'] = price_data['bid_price'] * spread_multiplier

            return price_data

        return None

    def scrape_with_fallback(self) -> List[Dict]:
        """
        Scrape prices with fallback to alternative method if main scraping fails
        """
        prices = self.scrape_all_prices() or []

        if len(prices) < 4:
            # One metal's row changing shape must not take the other three
            # with it: the alternative replaces the list only when it did
            # better (today it returns nothing at all).
            logger.warning(f"Main scrape incomplete ({len(prices)}/4), trying alternative method")
            alternative = self._scrape_alternative() or []
            if len(alternative) > len(prices):
                prices = alternative

        return prices

    def _scrape_alternative(self) -> List[Dict]:
        """
        Alternative scraping method using Kitco's widget/API endpoints
        """
        # Try Kitco's JSON feed if available
        try:
            # Kitco sometimes has JSON data embedded in the page
            response = self.session.get(self.BASE_URL, timeout=30)
            text = response.text

            # Look for JSON data in script tags
            import json
            script_pattern = r'<script[^>]*>([^<]*"price"[^<]*)</script>'
            matches = re.findall(script_pattern, text, re.I)

            for match in matches:
                try:
                    # Try to find JSON object
                    json_match = re.search(r'\{[^{}]*"price"[^{}]*\}', match)
                    if json_match:
                        data = json.loads(json_match.group())
                        # Process JSON data...
                except json.JSONDecodeError:
                    continue

        except Exception as e:
            logger.error(f"Alternative scrape failed: {e}")

        return []

    def save_to_database(self, prices: List[Dict]) -> int:
        """
        Save scraped prices to the database

        Args:
            prices: List of price dicts from scrape_all_prices()

        Returns:
            Number of records saved
        """
        from core.models import MetalPrice

        saved_count = 0
        for price_data in prices:
            try:
                # Save ALL extracted data including high/low prices
                MetalPrice.objects.create(
                    metal=price_data['metal'],
                    bid_price=price_data['bid_price'],
                    ask_price=price_data['ask_price'],
                    change_amount=price_data.get('change_amount', Decimal('0')),
                    change_percent=price_data.get('change_percent', Decimal('0')),
                    high_price=price_data.get('high_price'),
                    low_price=price_data.get('low_price'),
                    source='Kitco'
                )
                saved_count += 1
                logger.info(f"Saved {price_data['metal_name']} price: ${price_data['bid_price']} (Low: {price_data.get('low_price')}, High: {price_data.get('high_price')})")
            except Exception as e:
                logger.error(f"Failed to save {price_data.get('metal', 'unknown')} price: {e}")

        return saved_count


def scrape_and_save_metals_prices() -> Dict:
    """
    Main function to scrape Kitco and save prices to database.
    Call this from scheduled task or management command.

    Returns:
        Dict with scrape results
    """
    scraper = KitcoScraper()
    prices = scraper.scrape_with_fallback()

    if prices:
        saved = scraper.save_to_database(prices)
        return {
            'success': True,
            'scraped': len(prices),
            'saved': saved,
            'timestamp': datetime.now().isoformat(),
            'metals': [p['metal'] for p in prices]
        }
    else:
        return {
            'success': False,
            'error': 'No prices scraped',
            'timestamp': datetime.now().isoformat()
        }
