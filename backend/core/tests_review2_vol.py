"""
Stockwatch volume: every venue's, less a venue row that can only be a bad
print (review 2, finding 8).

b149 read the listing exchange's row alone to keep out Alpha's bad prints
(ABX on 2026-09-28: consolidated 305,390.4K, of which Alpha 300,173.9K,
against 3,379.6K on the TSX). That also dropped the ATS volume juniors
genuinely trade, understating RPX about 3x (1,263.0K traded, 397.5K on the
TSX-V). Volume is now the consolidated all-venue total less any non-listing
venue row more than 10x every other venue combined and over 1,000,000 shares.
Price, change and open-high-low still come from the listing row.

The quote tables below are Stockwatch's markup, fetched read-only from
https://www.stockwatch.com/Quote/Detail?<X>:<SYM> with a browser user agent,
as the scraper fetches them. All but RPX_0928_CLOSE are verbatim; that one is
the copy in core/tests_decide_k3.py with the venue rows cut to the TSX-V and
NEO ATS, the full page having been overwritten by a later fetch. Volumes in
the comments are consolidated / b149 (listing row) / this rule, in shares.

    page                      consolidated      b149    this rule
    ABX  2026-09-28 close      305,390,400  3,379,600   5,216,500  Alpha bad print out
    ASM  2026-09-29 09:48      400,124,300     81,600     120,100  Alpha bad print out
    RPX  2026-09-28 close        1,263,000    397,500   1,263,000
    RPX  2026-09-28 15:30          879,500    290,500     879,500
    OCG  2026-09-28 close        1,625,300    597,500   1,625,300
    NCAU 2026-09-29 09:42           85,600      9,000      85,600  Omega 6.7x the TSX-V
    AXO  2026-09-29 09:30            1,700        200       1,700  MatchNOW 7.5x the TSX-V
    QZM  2026-09-29 09:30            2,000          0       2,000  lone Omega trade
"""
from decimal import Decimal
from unittest import mock

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

# ABX, T:ABX fetched 2026-09-29 06:02 ET: the Sep 28 session, all eleven venue rows.
ABX_0928_CLOSE = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCABX-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:ABX">ABX</a><span> - T</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCABX-">0.1</td><td class="xright xdividerbid"><span class="UpdB">58.11</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">58.40</span></td><td class="as xsmall UpdF">2.9</td><td class="UpdL">58.18</td><td class=" xred UpdC">-2.52</td><td class="xsmall UpdCP  xred">-4.2</td><td class="q-regright UpdV">305,390.4</td><td class="q-smright UpdW">17,893,339</td><td class="xsmall UpdT">26,189</td><td class="xsmall xcentre"><span class="UpdO">58.00</span>&nbsp;&nbsp;<span class="UpdH">59.09</span>&nbsp;&nbsp;<span class="UpdI">57.55</span></td><td class="xsmall xcentre">74.00&nbsp;&nbsp;42.62</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre">Sep 28</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:ABX&amp;exchange=T&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-T">\n'
    '\t\t\t\t\t<td class="syma">TSX - T</td><td class="bs xsmall UpdD UpdDCABX-">0.1</td><td class="xright xdividerbid"><span class="UpdB">58.11</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">58.40</span></td><td class="as xsmall UpdF">2.9</td><td class="UpdL">58.18</td><td class=" xred UpdC">-2.52</td><td class="xsmall UpdCP  xred">-4.2</td><td class="q-regright UpdV">3,379.6</td><td class="q-smright UpdW">196,429</td><td class="xsmall UpdT">15,673</td><td class="xsmall xcentre"><span class="UpdO">58.00</span>&nbsp;&nbsp;<span class="UpdH">59.09</span>&nbsp;&nbsp;<span class="UpdI">57.55</span></td><td class="xsmall xcentre">74.00&nbsp;&nbsp;42.62</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-U">\n'
    '\t\t\t\t\t<td class="syma">NEO ATS - U</td><td colspan="5">&nbsp;</td><td class="UpdL">58.20</td><td class=" xred UpdC">-2.50</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">186.3</td><td class="q-smright UpdW">10,835</td><td class="xsmall UpdT">666</td><td class="xsmall xcentre"><span class="UpdO">58.03</span>&nbsp;&nbsp;<span class="UpdH">59.03</span>&nbsp;&nbsp;<span class="UpdI">57.55</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-A">\n'
    '\t\t\t\t\t<td class="syma">Alpha - A</td><td colspan="5">&nbsp;</td><td class="UpdL">58.22</td><td class=" xred UpdC">-2.48</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">300,173.9</td><td class="q-smright UpdW">17,590,109</td><td class="xsmall UpdT">1,030</td><td class="xsmall xcentre"><span class="UpdO">58.02</span>&nbsp;&nbsp;<span class="UpdH">59.04</span>&nbsp;&nbsp;<span class="UpdI">57.58</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-O">\n'
    '\t\t\t\t\t<td class="syma">Omega - O</td><td colspan="5">&nbsp;</td><td class="UpdL">58.21</td><td class=" xred UpdC">-2.49</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">98.9</td><td class="q-smright UpdW">5,736</td><td class="xsmall UpdT">762</td><td class="xsmall xcentre"><span class="UpdO">58.02</span>&nbsp;&nbsp;<span class="UpdH">59.08</span>&nbsp;&nbsp;<span class="UpdI">57.57</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-P">\n'
    '\t\t\t\t\t<td class="syma">CSE ATS - P</td><td colspan="5">&nbsp;</td><td class="UpdL">58.22</td><td class=" xred UpdC">-2.48</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">61.0</td><td class="q-smright UpdW">3,548</td><td class="xsmall UpdT">339</td><td class="xsmall xcentre"><span class="UpdO">57.92</span>&nbsp;&nbsp;<span class="UpdH">59.02</span>&nbsp;&nbsp;<span class="UpdI">57.72</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-X">\n'
    '\t\t\t\t\t<td class="syma">CXC - X</td><td colspan="5">&nbsp;</td><td class="UpdL">58.22</td><td class=" xred UpdC">-2.48</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">961.6</td><td class="q-smright UpdW">56,006</td><td class="xsmall UpdT">3,500</td><td class="xsmall xcentre"><span class="UpdO">57.99</span>&nbsp;&nbsp;<span class="UpdH">59.08</span>&nbsp;&nbsp;<span class="UpdI">57.57</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-H">\n'
    '\t\t\t\t\t<td class="syma">CX2 - H</td><td colspan="5">&nbsp;</td><td class="UpdL">58.23</td><td class=" xred UpdC">-2.47</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">97.5</td><td class="q-smright UpdW">5,653</td><td class="xsmall UpdT">728</td><td class="xsmall xcentre"><span class="UpdO">58.05</span>&nbsp;&nbsp;<span class="UpdH">59.06</span>&nbsp;&nbsp;<span class="UpdI">57.63</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-D">\n'
    '\t\t\t\t\t<td class="syma">CXD - D</td><td colspan="5">&nbsp;</td><td class="UpdL">58.175</td><td class=" xred UpdC">-2.525</td><td class="xsmall UpdCP  xred">-4.2</td><td class="q-regright UpdV">119.6</td><td class="q-smright UpdW">6,916</td><td class="xsmall UpdT">1,247</td><td class="xsmall xcentre"><span class="UpdO">57.99</span>&nbsp;&nbsp;<span class="UpdH">59.00</span>&nbsp;&nbsp;<span class="UpdI">57.67</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-M">\n'
    '\t\t\t\t\t<td class="syma">MatchNOW - M</td><td colspan="5">&nbsp;</td><td class="UpdL">60.70</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">123.0</td><td class="q-smright UpdW">7,111</td><td class="xsmall UpdT">1,275</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 11-20</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-Y">\n'
    '\t\t\t\t\t<td class="syma">Lynx - Y</td><td colspan="5">&nbsp;</td><td class="UpdL">58.22</td><td class=" xred UpdC">-2.48</td><td class="xsmall UpdCP  xred">-4.1</td><td class="q-regright UpdV">187.3</td><td class="q-smright UpdW">10,898</td><td class="xsmall UpdT">927</td><td class="xsmall xcentre"><span class="UpdO">57.85</span>&nbsp;&nbsp;<span class="UpdH">59.06</span>&nbsp;&nbsp;<span class="UpdI">57.66</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCABX-S">\n'
    '\t\t\t\t\t<td class="syma">CS2 - S</td><td colspan="5">&nbsp;</td><td class="UpdL">58.25</td><td class=" xred UpdC">-2.45</td><td class="xsmall UpdCP  xred">-4.0</td><td class="q-regright UpdV">1.7</td><td class="q-smright UpdW">98</td><td class="xsmall UpdT">42</td><td class="xsmall xcentre"><span class="UpdO">58.25</span>&nbsp;&nbsp;<span class="UpdH">58.25</span>&nbsp;&nbsp;<span class="UpdI">58.25</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)

# ASM, T:ASM fetched 2026-09-29 10:06 ET (15-minute delay, last trade 09:48): Alpha 400,004.2K in 23 trades.
ASM_0929_0948 = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCASM-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:ASM">ASM</a><span> - T</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCASM-">0.7</td><td class="xright xdividerbid"><span class="UpdB">7.89</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">7.90</span></td><td class="as xsmall UpdF">1.1</td><td class="UpdL">7.90</td><td class=" xred UpdC">-0.05</td><td class="xsmall UpdCP  xred">-0.6</td><td class="q-regright UpdV">400,124.3</td><td class="q-smright UpdW">3,162,947</td><td class="xsmall UpdT">504</td><td class="xsmall xcentre"><span class="UpdO">8.00</span>&nbsp;&nbsp;<span class="UpdH">8.00</span>&nbsp;&nbsp;<span class="UpdI">7.87</span></td><td class="xsmall xcentre">16.11&nbsp;&nbsp;5.67</td><td class="xsmall xcentre UpdE">09:48:01</td><td class="xsmall xcentre">Sep 09</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:ASM&amp;exchange=T&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-T">\n'
    '\t\t\t\t\t<td class="syma">TSX - T</td><td class="bs xsmall UpdD UpdDCASM-">0.7</td><td class="xright xdividerbid"><span class="UpdB">7.89</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">7.90</span></td><td class="as xsmall UpdF">1.1</td><td class="UpdL">7.90</td><td class=" xred UpdC">-0.05</td><td class="xsmall UpdCP  xred">-0.6</td><td class="q-regright UpdV">81.6</td><td class="q-smright UpdW">629</td><td class="xsmall UpdT">269</td><td class="xsmall xcentre"><span class="UpdO">8.00</span>&nbsp;&nbsp;<span class="UpdH">8.00</span>&nbsp;&nbsp;<span class="UpdI">7.87</span></td><td class="xsmall xcentre">16.11&nbsp;&nbsp;5.67</td><td class="xsmall xcentre UpdE">09:48:01</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-U">\n'
    '\t\t\t\t\t<td class="syma">NEO ATS - U</td><td colspan="5">&nbsp;</td><td class="UpdL">7.90</td><td class=" xred UpdC">-0.05</td><td class="xsmall UpdCP  xred">-0.6</td><td class="q-regright UpdV">2.7</td><td class="q-smright UpdW">20</td><td class="xsmall UpdT">14</td><td class="xsmall xcentre"><span class="UpdO">7.94</span>&nbsp;&nbsp;<span class="UpdH">7.98</span>&nbsp;&nbsp;<span class="UpdI">7.88</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:47:28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-A">\n'
    '\t\t\t\t\t<td class="syma">Alpha - A</td><td colspan="5">&nbsp;</td><td class="UpdL">7.89</td><td class=" xred UpdC">-0.06</td><td class="xsmall UpdCP  xred">-0.8</td><td class="q-regright UpdV">400,004.2</td><td class="q-smright UpdW">3,162,032</td><td class="xsmall UpdT">23</td><td class="xsmall xcentre"><span class="UpdO">7.97</span>&nbsp;&nbsp;<span class="UpdH">7.97</span>&nbsp;&nbsp;<span class="UpdI">7.88</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:46:41</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-O">\n'
    '\t\t\t\t\t<td class="syma">Omega - O</td><td colspan="5">&nbsp;</td><td class="UpdL">7.91</td><td class=" xred UpdC">-0.04</td><td class="xsmall UpdCP  xred">-0.5</td><td class="q-regright UpdV">2.0</td><td class="q-smright UpdW">14</td><td class="xsmall UpdT">18</td><td class="xsmall xcentre"><span class="UpdO">7.92</span>&nbsp;&nbsp;<span class="UpdH">7.98</span>&nbsp;&nbsp;<span class="UpdI">7.88</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:47:29</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-P">\n'
    '\t\t\t\t\t<td class="syma">CSE ATS - P</td><td colspan="5">&nbsp;</td><td class="UpdL">7.89</td><td class=" xred UpdC">-0.06</td><td class="xsmall UpdCP  xred">-0.8</td><td class="q-regright UpdV">0.6</td><td class="q-smright UpdW">4</td><td class="xsmall UpdT">5</td><td class="xsmall xcentre"><span class="UpdO">7.94</span>&nbsp;&nbsp;<span class="UpdH">7.95</span>&nbsp;&nbsp;<span class="UpdI">7.89</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:34:50</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-X">\n'
    '\t\t\t\t\t<td class="syma">CXC - X</td><td colspan="5">&nbsp;</td><td class="UpdL">7.91</td><td class=" xred UpdC">-0.04</td><td class="xsmall UpdCP  xred">-0.5</td><td class="q-regright UpdV">11.9</td><td class="q-smright UpdW">90</td><td class="xsmall UpdT">49</td><td class="xsmall xcentre"><span class="UpdO">7.94</span>&nbsp;&nbsp;<span class="UpdH">7.96</span>&nbsp;&nbsp;<span class="UpdI">7.87</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:47:49</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-H">\n'
    '\t\t\t\t\t<td class="syma">CX2 - H</td><td colspan="5">&nbsp;</td><td class="UpdL">7.88</td><td class=" xred UpdC">-0.07</td><td class="xsmall UpdCP  xred">-0.9</td><td class="q-regright UpdV">2.7</td><td class="q-smright UpdW">20</td><td class="xsmall UpdT">13</td><td class="xsmall xcentre"><span class="UpdO">7.92</span>&nbsp;&nbsp;<span class="UpdH">7.98</span>&nbsp;&nbsp;<span class="UpdI">7.87</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:44:10</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-D">\n'
    '\t\t\t\t\t<td class="syma">CXD - D</td><td colspan="5">&nbsp;</td><td class="UpdL">7.905</td><td class=" xred UpdC">-0.045</td><td class="xsmall UpdCP  xred">-0.6</td><td class="q-regright UpdV">2.1</td><td class="q-smright UpdW">14</td><td class="xsmall UpdT">23</td><td class="xsmall xcentre"><span class="UpdO">7.965</span>&nbsp;&nbsp;<span class="UpdH">7.965</span>&nbsp;&nbsp;<span class="UpdI">7.87</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:47:29</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-M">\n'
    '\t\t\t\t\t<td class="syma">MatchNOW - M</td><td colspan="5">&nbsp;</td><td class="UpdL">7.95</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">10.6</td><td class="q-smright UpdW">79</td><td class="xsmall UpdT">66</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 11/20</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-I">\n'
    '\t\t\t\t\t<td class="syma">Instinet - I</td><td colspan="5">&nbsp;</td><td class="UpdL">7.885</td><td class=" xred UpdC">-0.065</td><td class="xsmall UpdCP  xred">-0.8</td><td class="q-regright UpdV">0.3</td><td class="q-smright UpdW">2</td><td class="xsmall UpdT">3</td><td class="xsmall xcentre"><span class="UpdO">7.92</span>&nbsp;&nbsp;<span class="UpdH">7.92</span>&nbsp;&nbsp;<span class="UpdI">7.885</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:40:32</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-Y">\n'
    '\t\t\t\t\t<td class="syma">Lynx - Y</td><td colspan="5">&nbsp;</td><td class="UpdL">7.89</td><td class=" xred UpdC">-0.06</td><td class="xsmall UpdCP  xred">-0.8</td><td class="q-regright UpdV">5.4</td><td class="q-smright UpdW">41</td><td class="xsmall UpdT">20</td><td class="xsmall xcentre"><span class="UpdO">7.92</span>&nbsp;&nbsp;<span class="UpdH">7.92</span>&nbsp;&nbsp;<span class="UpdI">7.88</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:46:06</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCASM-S">\n'
    '\t\t\t\t\t<td class="syma">CS2 - S</td><td colspan="5">&nbsp;</td><td class="UpdL">7.93</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-0.3</td><td class="q-regright UpdV">0.2</td><td class="q-smright UpdW">2</td><td class="xsmall UpdT">1</td><td class="xsmall xcentre"><span class="UpdO">7.93</span>&nbsp;&nbsp;<span class="UpdH">7.93</span>&nbsp;&nbsp;<span class="UpdI">7.93</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:37:52</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)

# RPX, V:RPX fetched 2026-09-29 before 06:20 ET: the Sep 28 session. The full page was not kept; this is
# the copy in core/tests_decide_k3.py, venue rows cut to the TSX-V and NEO ATS, markup otherwise verbatim.
RPX_0928_CLOSE = (
    '<table border="1" cellspacing="0" class="Quote xaltrow Generic" id="MainContent_Quote1_Table1_Table1" style="border-collapse:collapse;border-collapse:collapse;"><thead><tr class="xheader"><th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th></tr></thead><tbody><tr class="Upd UpdCRPX-"><td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:RPX">RPX</a><span> - V</span><span class="Name"></span><span></span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCRPX-">5.0</td><td class="xright xdividerbid"><span class="UpdB">0.185</span></td><td class="xcentre xdivider">·</td><td class="xleft xdividerask"><span class="UpdA">0.20</span></td><td class="as xsmall UpdF">17.5</td><td class="UpdL">0.185</td><td class="xgreen UpdC">+0.005</td><td class="xsmall UpdCP xgreen">2.8</td><td class="q-regright UpdV">1,263.0</td><td class="q-smright UpdW">207</td><td class="xsmall UpdT">380</td><td class="xsmall xcentre"><span class="UpdO">0.18</span><span class="UpdH">0.195</span><span class="UpdI">0.17</span></td><td class="xsmall xcentre">0.27\xa0\xa00.125</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre">Sep 16</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:RPX&amp;exchange=V&amp;RT=Y">RT 2¢</a></td></tr><tr class="atsrowCRPX-V"><td class="syma">TSX-V - V</td><td class="bs xsmall UpdD UpdDCRPX-">5.0</td><td class="xright xdividerbid"><span class="UpdB">0.185</span></td><td class="xcentre xdivider">·</td><td class="xleft xdividerask"><span class="UpdA">0.20</span></td><td class="as xsmall UpdF">17.5</td><td class="UpdL">0.195</td><td class="xgreen UpdC">+0.015</td><td class="xsmall UpdCP xgreen">8.3</td><td class="q-regright UpdV">397.5</td><td class="q-smright UpdW">67</td><td class="xsmall UpdT">96</td><td class="xsmall xcentre"><span class="UpdO">0.18</span><span class="UpdH">0.195</span><span class="UpdI">0.17</span></td><td class="xsmall xcentre">0.27\xa0\xa00.125</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td></tr><tr class="atsrowCRPX-U"><td class="syma">NEO ATS - U</td><td colspan="5"></td><td class="UpdL">0.19</td><td class="xgreen UpdC">+0.01</td><td class="xsmall UpdCP xgreen">5.6</td><td class="q-regright UpdV">213.5</td><td class="q-smright UpdW">30</td><td class="xsmall UpdT">112</td><td class="xsmall xcentre"><span class="UpdO">0.18</span><span class="UpdH">0.195</span><span class="UpdI">0.17</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td></tr></tbody></table>'
)

# RPX, V:RPX fetched 2026-09-28 15:50 ET (last trade 15:30), all ten venue rows.
RPX_0928_1530 = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCRPX-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:RPX">RPX</a><span> - V</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCRPX-">50.0</td><td class="xright xdividerbid"><span class="UpdB">0.185</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.19</span></td><td class="as xsmall UpdF">58.5</td><td class="UpdL">0.19</td><td class=" xgreen UpdC">+0.01</td><td class="xsmall UpdCP  xgreen">5.6</td><td class="q-regright UpdV">879.5</td><td class="q-smright UpdW">140</td><td class="xsmall UpdT">306</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.19</span>&nbsp;&nbsp;<span class="UpdI">0.17</span></td><td class="xsmall xcentre">0.27&nbsp;&nbsp;0.125</td><td class="xsmall xcentre UpdE">15:30:01</td><td class="xsmall xcentre">Sep 16</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:RPX&amp;exchange=V&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-V">\n'
    '\t\t\t\t\t<td class="syma">TSX-V - V</td><td class="bs xsmall UpdD UpdDCRPX-">50.0</td><td class="xright xdividerbid"><span class="UpdB">0.185</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.19</span></td><td class="as xsmall UpdF">58.5</td><td class="UpdL">0.185</td><td class=" xgreen UpdC">+0.005</td><td class="xsmall UpdCP  xgreen">2.8</td><td class="q-regright UpdV">290.5</td><td class="q-smright UpdW">48</td><td class="xsmall UpdT">83</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.19</span>&nbsp;&nbsp;<span class="UpdI">0.17</span></td><td class="xsmall xcentre">0.27&nbsp;&nbsp;0.125</td><td class="xsmall xcentre UpdE">15:22:40</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-U">\n'
    '\t\t\t\t\t<td class="syma">NEO ATS - U</td><td colspan="5">&nbsp;</td><td class="UpdL">0.18</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">97.5</td><td class="q-smright UpdW">11</td><td class="xsmall UpdT">77</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.18</span>&nbsp;&nbsp;<span class="UpdI">0.17</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">15:24:05</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-A">\n'
    '\t\t\t\t\t<td class="syma">Alpha - A</td><td colspan="5">&nbsp;</td><td class="UpdL">0.19</td><td class=" xgreen UpdC">+0.01</td><td class="xsmall UpdCP  xgreen">5.6</td><td class="q-regright UpdV">167.0</td><td class="q-smright UpdW">29</td><td class="xsmall UpdT">15</td><td class="xsmall xcentre"><span class="UpdO">0.175</span>&nbsp;&nbsp;<span class="UpdH">0.19</span>&nbsp;&nbsp;<span class="UpdI">0.175</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">14:59:31</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-O">\n'
    '\t\t\t\t\t<td class="syma">Omega - O</td><td colspan="5">&nbsp;</td><td class="UpdL">0.19</td><td class=" xgreen UpdC">+0.01</td><td class="xsmall UpdCP  xgreen">5.6</td><td class="q-regright UpdV">155.5</td><td class="q-smright UpdW">26</td><td class="xsmall UpdT">34</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.19</span>&nbsp;&nbsp;<span class="UpdI">0.17</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">15:30:01</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-X">\n'
    '\t\t\t\t\t<td class="syma">CXC - X</td><td colspan="5">&nbsp;</td><td class="UpdL">0.18</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">27.5</td><td class="q-smright UpdW">5</td><td class="xsmall UpdT">6</td><td class="xsmall xcentre"><span class="UpdO">0.175</span>&nbsp;&nbsp;<span class="UpdH">0.18</span>&nbsp;&nbsp;<span class="UpdI">0.175</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">14:46:57</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-H">\n'
    '\t\t\t\t\t<td class="syma">CX2 - H</td><td colspan="5">&nbsp;</td><td class="UpdL">0.18</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">15.5</td><td class="q-smright UpdW">2</td><td class="xsmall UpdT">7</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.18</span>&nbsp;&nbsp;<span class="UpdI">0.175</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">11:20:25</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-D">\n'
    '\t\t\t\t\t<td class="syma">CXD - D</td><td colspan="5">&nbsp;</td><td class="UpdL">0.18</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">14.2</td><td class="q-smright UpdW">1</td><td class="xsmall UpdT">53</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.18</span>&nbsp;&nbsp;<span class="UpdI">0.18</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">14:59:33</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-M">\n'
    '\t\t\t\t\t<td class="syma">MatchNOW - M</td><td colspan="5">&nbsp;</td><td class="UpdL">0.18</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">5.7</td><td class="q-smright UpdW"></td><td class="xsmall UpdT">13</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Jul 03-20</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-Y">\n'
    '\t\t\t\t\t<td class="syma">Lynx - Y</td><td colspan="5">&nbsp;</td><td class="UpdL">0.19</td><td class=" xgreen UpdC">+0.01</td><td class="xsmall UpdCP  xgreen">5.6</td><td class="q-regright UpdV">69.5</td><td class="q-smright UpdW">12</td><td class="xsmall UpdT">12</td><td class="xsmall xcentre"><span class="UpdO">0.18</span>&nbsp;&nbsp;<span class="UpdH">0.19</span>&nbsp;&nbsp;<span class="UpdI">0.18</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">14:51:13</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCRPX-S">\n'
    '\t\t\t\t\t<td class="syma">CS2 - S</td><td colspan="5">&nbsp;</td><td class="UpdL">0.17</td><td class=" xred UpdC">-0.01</td><td class="xsmall UpdCP  xred">-5.6</td><td class="q-regright UpdV">36.5</td><td class="q-smright UpdW">6</td><td class="xsmall UpdT">6</td><td class="xsmall xcentre"><span class="UpdO">0.175</span>&nbsp;&nbsp;<span class="UpdH">0.18</span>&nbsp;&nbsp;<span class="UpdI">0.17</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">11:43:34</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)

# OCG, T:OCG fetched 2026-09-29 06:09 ET: the Sep 28 session.
OCG_0928_CLOSE = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCOCG-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:OCG">OCG</a><span> - T</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCOCG-">29.5</td><td class="xright xdividerbid"><span class="UpdB">0.30</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.32</span></td><td class="as xsmall UpdF">23.0</td><td class="UpdL">0.305</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-6.2</td><td class="q-regright UpdV">1,625.3</td><td class="q-smright UpdW">478</td><td class="xsmall UpdT">450</td><td class="xsmall xcentre"><span class="UpdO">0.305</span>&nbsp;&nbsp;<span class="UpdH">0.315</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre">0.65&nbsp;&nbsp;0.245</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre">Sep 14</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:OCG&amp;exchange=T&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-T">\n'
    '\t\t\t\t\t<td class="syma">TSX - T</td><td class="bs xsmall UpdD UpdDCOCG-">29.5</td><td class="xright xdividerbid"><span class="UpdB">0.30</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.32</span></td><td class="as xsmall UpdF">23.0</td><td class="UpdL">0.305</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-6.2</td><td class="q-regright UpdV">597.5</td><td class="q-smright UpdW">172</td><td class="xsmall UpdT">211</td><td class="xsmall xcentre"><span class="UpdO">0.305</span>&nbsp;&nbsp;<span class="UpdH">0.315</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre">0.65&nbsp;&nbsp;0.245</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-U">\n'
    '\t\t\t\t\t<td class="syma">NEO ATS - U</td><td colspan="5">&nbsp;</td><td class="UpdL">0.30</td><td class=" xred UpdC">-0.025</td><td class="xsmall UpdCP  xred">-7.7</td><td class="q-regright UpdV">373.7</td><td class="q-smright UpdW">112</td><td class="xsmall UpdT">54</td><td class="xsmall xcentre"><span class="UpdO">0.31</span>&nbsp;&nbsp;<span class="UpdH">0.31</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-A">\n'
    '\t\t\t\t\t<td class="syma">Alpha - A</td><td colspan="5">&nbsp;</td><td class="UpdL">0.30</td><td class=" xred UpdC">-0.025</td><td class="xsmall UpdCP  xred">-7.7</td><td class="q-regright UpdV">123.7</td><td class="q-smright UpdW">37</td><td class="xsmall UpdT">29</td><td class="xsmall xcentre"><span class="UpdO">0.305</span>&nbsp;&nbsp;<span class="UpdH">0.315</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-O">\n'
    '\t\t\t\t\t<td class="syma">Omega - O</td><td colspan="5">&nbsp;</td><td class="UpdL">0.305</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-6.2</td><td class="q-regright UpdV">254.5</td><td class="q-smright UpdW">76</td><td class="xsmall UpdT">66</td><td class="xsmall xcentre"><span class="UpdO">0.31</span>&nbsp;&nbsp;<span class="UpdH">0.315</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-P">\n'
    '\t\t\t\t\t<td class="syma">CSE ATS - P</td><td colspan="5">&nbsp;</td><td class="UpdL">0.31</td><td class=" xred UpdC">-0.015</td><td class="xsmall UpdCP  xred">-4.6</td><td class="q-regright UpdV">3.3</td><td class="q-smright UpdW">1</td><td class="xsmall UpdT">3</td><td class="xsmall xcentre"><span class="UpdO">0.31</span>&nbsp;&nbsp;<span class="UpdH">0.31</span>&nbsp;&nbsp;<span class="UpdI">0.31</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-X">\n'
    '\t\t\t\t\t<td class="syma">CXC - X</td><td colspan="5">&nbsp;</td><td class="UpdL">0.305</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-6.2</td><td class="q-regright UpdV">22.0</td><td class="q-smright UpdW">6</td><td class="xsmall UpdT">8</td><td class="xsmall xcentre"><span class="UpdO">0.31</span>&nbsp;&nbsp;<span class="UpdH">0.31</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-H">\n'
    '\t\t\t\t\t<td class="syma">CX2 - H</td><td colspan="5">&nbsp;</td><td class="UpdL">0.305</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-6.2</td><td class="q-regright UpdV">79.0</td><td class="q-smright UpdW">23</td><td class="xsmall UpdT">23</td><td class="xsmall xcentre"><span class="UpdO">0.31</span>&nbsp;&nbsp;<span class="UpdH">0.315</span>&nbsp;&nbsp;<span class="UpdI">0.30</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-D">\n'
    '\t\t\t\t\t<td class="syma">CXD - D</td><td colspan="5">&nbsp;</td><td class="UpdL">0.3125</td><td class=" xred UpdC">-0.0125</td><td class="xsmall UpdCP  xred">-3.8</td><td class="q-regright UpdV">39.7</td><td class="q-smright UpdW">12</td><td class="xsmall UpdT">25</td><td class="xsmall xcentre"><span class="UpdO">0.3075</span>&nbsp;&nbsp;<span class="UpdH">0.3125</span>&nbsp;&nbsp;<span class="UpdI">0.3025</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-M">\n'
    '\t\t\t\t\t<td class="syma">MatchNOW - M</td><td colspan="5">&nbsp;</td><td class="UpdL">0.325</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">34.4</td><td class="q-smright UpdW">10</td><td class="xsmall UpdT">22</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE"></td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCOCG-Y">\n'
    '\t\t\t\t\t<td class="syma">Lynx - Y</td><td colspan="5">&nbsp;</td><td class="UpdL">0.305</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-6.2</td><td class="q-regright UpdV">97.5</td><td class="q-smright UpdW">30</td><td class="xsmall UpdT">9</td><td class="xsmall xcentre"><span class="UpdO">0.31</span>&nbsp;&nbsp;<span class="UpdH">0.31</span>&nbsp;&nbsp;<span class="UpdI">0.305</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)

# NCAU, V:NCAU fetched 2026-09-29 10:05 ET: Omega 60.0K against 9.0K on the TSX-V.
NCAU_0929_0942 = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCNCAU-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:NCAU">NCAU</a><span> - V</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCNCAU-">39.0</td><td class="xright xdividerbid"><span class="UpdB">0.355</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.365</span></td><td class="as xsmall UpdF">7.5</td><td class="UpdL">0.355</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">85.6</td><td class="q-smright UpdW">30</td><td class="xsmall UpdT">21</td><td class="xsmall xcentre"><span class="UpdO">0.365</span>&nbsp;&nbsp;<span class="UpdH">0.365</span>&nbsp;&nbsp;<span class="UpdI">0.355</span></td><td class="xsmall xcentre">0.90&nbsp;&nbsp;0.27</td><td class="xsmall xcentre UpdE">09:42:48</td><td class="xsmall xcentre">Sep 17</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:NCAU&amp;exchange=V&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCNCAU-V">\n'
    '\t\t\t\t\t<td class="syma">TSX-V - V</td><td class="bs xsmall UpdD UpdDCNCAU-">39.0</td><td class="xright xdividerbid"><span class="UpdB">0.355</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.365</span></td><td class="as xsmall UpdF">7.5</td><td class="UpdL">0.36</td><td class=" xgreen UpdC">+0.005</td><td class="xsmall UpdCP  xgreen">1.4</td><td class="q-regright UpdV">9.0</td><td class="q-smright UpdW">3</td><td class="xsmall UpdT">7</td><td class="xsmall xcentre"><span class="UpdO">0.365</span>&nbsp;&nbsp;<span class="UpdH">0.365</span>&nbsp;&nbsp;<span class="UpdI">0.355</span></td><td class="xsmall xcentre">0.90&nbsp;&nbsp;0.27</td><td class="xsmall xcentre UpdE">09:41:42</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCNCAU-O">\n'
    '\t\t\t\t\t<td class="syma">Omega - O</td><td colspan="5">&nbsp;</td><td class="UpdL">0.355</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">60.0</td><td class="q-smright UpdW">21</td><td class="xsmall UpdT">10</td><td class="xsmall xcentre"><span class="UpdO">0.36</span>&nbsp;&nbsp;<span class="UpdH">0.36</span>&nbsp;&nbsp;<span class="UpdI">0.355</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:42:48</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCNCAU-H">\n'
    '\t\t\t\t\t<td class="syma">CX2 - H</td><td colspan="5">&nbsp;</td><td class="UpdL">0.36</td><td class=" xgreen UpdC">+0.005</td><td class="xsmall UpdCP  xgreen">1.4</td><td class="q-regright UpdV">16.5</td><td class="q-smright UpdW">6</td><td class="xsmall UpdT">3</td><td class="xsmall xcentre"><span class="UpdO">0.36</span>&nbsp;&nbsp;<span class="UpdH">0.36</span>&nbsp;&nbsp;<span class="UpdI">0.36</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:41:42</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCNCAU-D">\n'
    '\t\t\t\t\t<td class="syma">CXD - D</td><td colspan="5">&nbsp;</td><td class="UpdL">0.355</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">0.03</td><td class="q-smright UpdW"></td><td class="xsmall UpdT">1</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)

# AXO, V:AXO fetched 2026-09-29 10:06 ET: MatchNOW 1.5K against 0.2K on the TSX-V.
AXO_0929_0930 = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCAXO-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:AXO">AXO</a><span> - V</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCAXO-">0.8</td><td class="xright xdividerbid"><span class="UpdB">1.08</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">1.12</span></td><td class="as xsmall UpdF">1.6</td><td class="UpdL">1.18</td><td class=" xgreen UpdC">+0.09</td><td class="xsmall UpdCP  xgreen">8.3</td><td class="q-regright UpdV">1.7</td><td class="q-smright UpdW">2</td><td class="xsmall UpdT">7</td><td class="xsmall xcentre"><span class="UpdO">1.18</span>&nbsp;&nbsp;<span class="UpdH">1.18</span>&nbsp;&nbsp;<span class="UpdI">1.18</span></td><td class="xsmall xcentre">1.21&nbsp;&nbsp;0.305</td><td class="xsmall xcentre UpdE">09:30:00</td><td class="xsmall xcentre">Sep 14</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:AXO&amp;exchange=V&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCAXO-V">\n'
    '\t\t\t\t\t<td class="syma">TSX-V - V</td><td class="bs xsmall UpdD UpdDCAXO-">0.8</td><td class="xright xdividerbid"><span class="UpdB">1.08</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">1.12</span></td><td class="as xsmall UpdF">1.6</td><td class="UpdL">1.18</td><td class=" xgreen UpdC">+0.09</td><td class="xsmall UpdCP  xgreen">8.3</td><td class="q-regright UpdV">0.2</td><td class="q-smright UpdW">0</td><td class="xsmall UpdT">2</td><td class="xsmall xcentre"><span class="UpdO">1.18</span>&nbsp;&nbsp;<span class="UpdH">1.18</span>&nbsp;&nbsp;<span class="UpdI">1.18</span></td><td class="xsmall xcentre">1.21&nbsp;&nbsp;0.305</td><td class="xsmall xcentre UpdE">09:30:00</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCAXO-U">\n'
    '\t\t\t\t\t<td class="syma">NEO ATS - U</td><td colspan="5">&nbsp;</td><td class="UpdL">1.09</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">0.06</td><td class="q-smright UpdW"></td><td class="xsmall UpdT">2</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCAXO-M">\n'
    '\t\t\t\t\t<td class="syma">MatchNOW - M</td><td colspan="5">&nbsp;</td><td class="UpdL">1.09</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV">1.5</td><td class="q-smright UpdW">2</td><td class="xsmall UpdT">3</td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE"></td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)

# QZM, V:QZM fetched 2026-09-29 10:06 ET: one 2.0K trade on Omega, none on the TSX-V.
QZM_0929_0930 = (
    '<table id="MainContent_Quote1_Table1_Table1" class=" Quote xaltrow Generic" cellspacing="0" border="1" style="border-collapse:collapse;border-collapse:collapse;">\n'
    '\t\t\t<thead>\n'
    '\t\t\t\t<tr class="xheader">\n'
    '\t\t\t\t\t<th class="light">Sym-X</th><th colspan="5">Bid - Ask</th><th>Last</th><th>Chg</th><th>%Ch</th><th>Vol</th><th>$Vol</th><th>#Tr</th><th>Open-Hi-Lo</th><th>Year Hi-Lo</th><th>Last Tr</th><th>News</th><th>Delay</th>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</thead><tbody>\n'
    '\t\t\t\t<tr class="Upd UpdCQZM-">\n'
    '\t\t\t\t\t<td class="sym"><a class="qn Name" href="/Quote/Fundamentals?C:QZM">QZM</a><span> - V</span><span class="Name"></span><span>&nbsp;&nbsp;</span><button class="atstogglebutton" style="font-weight:bold;">↑ATS</button></td><td class="bs xsmall UpdD UpdDCQZM-">5.0</td><td class="xright xdividerbid"><span class="UpdB">0.37</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.41</span></td><td class="as xsmall UpdF">1.0</td><td class="UpdL">0.37</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-5.1</td><td class="q-regright UpdV">2.0</td><td class="q-smright UpdW">1</td><td class="xsmall UpdT">1</td><td class="xsmall xcentre"><span class="UpdO">0.37</span>&nbsp;&nbsp;<span class="UpdH">0.37</span>&nbsp;&nbsp;<span class="UpdI">0.37</span></td><td class="xsmall xcentre">0.99&nbsp;&nbsp;0.315</td><td class="xsmall xcentre UpdE">09:30:11</td><td class="xsmall xcentre">Sep 24</td><td class="xsmall xcentre"><span>15 min </span><a href="/Quote/Detail?C:QZM&amp;exchange=V&amp;RT=Y">RT 2&cent;</a></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCQZM-V">\n'
    '\t\t\t\t\t<td class="syma">TSX-V - V</td><td class="bs xsmall UpdD UpdDCQZM-">5.0</td><td class="xright xdividerbid"><span class="UpdB">0.37</span></td><td class="xcentre xdivider">&middot;</td><td class="xleft xdividerask"><span class="UpdA">0.41</span></td><td class="as xsmall UpdF">1.0</td><td class="UpdL">0.39</td><td class=" UpdC"></td><td class="xsmall UpdCP "></td><td class="q-regright UpdV"></td><td class="q-smright UpdW"></td><td class="xsmall UpdT"></td><td class="xsmall xcentre"><span class="UpdO"></span>&nbsp;&nbsp;<span class="UpdH"></span>&nbsp;&nbsp;<span class="UpdI"></span></td><td class="xsmall xcentre">0.99&nbsp;&nbsp;0.315</td><td class="xsmall xcentre UpdE">Sep 28</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr><tr class="atsrowCQZM-O">\n'
    '\t\t\t\t\t<td class="syma">Omega - O</td><td colspan="5">&nbsp;</td><td class="UpdL">0.37</td><td class=" xred UpdC">-0.02</td><td class="xsmall UpdCP  xred">-5.1</td><td class="q-regright UpdV">2.0</td><td class="q-smright UpdW">1</td><td class="xsmall UpdT">1</td><td class="xsmall xcentre"><span class="UpdO">0.37</span>&nbsp;&nbsp;<span class="UpdH">0.37</span>&nbsp;&nbsp;<span class="UpdI">0.37</span></td><td class="xsmall xcentre"></td><td class="xsmall xcentre UpdE">09:30:11</td><td class="xsmall xcentre"></td><td class="xsmall xcentre"><span>15 min </span></td>\n'
    '\t\t\t\t</tr>\n'
    '\t\t\t</tbody>\n'
    '\t\t</table>'
)


def _table(html):
    return BeautifulSoup(html, 'html.parser').find('table', class_='Quote')


class CapturedPageVolumeTests(SimpleTestCase):
    """The rule against real pages; close must match what b149 stored."""

    def setUp(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper
        self.scraper = StockPriceScraper()

    def parse(self, html, sym, letter):
        q = self.scraper._parse_quote_table(_table(html), sym, letter)
        self.assertIsNotNone(q)
        # Well-defined for the first fetch after the reset: a whole, non-negative share count.
        self.assertIsInstance(q['volume'], int)
        self.assertGreaterEqual(q['volume'], 0)
        return q

    def test_abx_alpha_bad_print_is_left_out(self):
        with self.assertLogs('mcp_servers.stock_price_scraper', 'WARNING') as logs:
            q = self.parse(ABX_0928_CLOSE, 'ABX', 'T')
        # 305,390.4K less Alpha's 300,173.9K: the TSX's 3,379.6K plus 1,836.9K on nine other venues.
        self.assertEqual(q['volume'], 5216500)
        self.assertIn("Alpha - A's 300,173,900 shares", logs.output[0])
        self.assertEqual(q['close'], Decimal('58.18'))
        self.assertEqual((q['open'], q['high'], q['low']),
                         (Decimal('58.00'), Decimal('59.09'), Decimal('57.55')))

    def test_asm_alpha_bad_print_is_left_out(self):
        # 400,004.2K shares in 23 trades, more than Avino has outstanding.
        with self.assertLogs('mcp_servers.stock_price_scraper', 'WARNING'):
            q = self.parse(ASM_0929_0948, 'ASM', 'T')
        self.assertEqual(q['volume'], 120100)
        self.assertEqual(q['close'], Decimal('7.90'))

    def test_rpx_keeps_its_ats_volume(self):
        q = self.parse(RPX_0928_CLOSE, 'RPX', 'V')
        self.assertEqual(q['volume'], 1263000)            # b149: 397,500
        self.assertEqual(q['close'], Decimal('0.195'))    # the TSX-V last, as b149 read it
        self.assertEqual(q['change'], Decimal('0.015'))
        q = self.parse(RPX_0928_1530, 'RPX', 'V')
        self.assertEqual(q['volume'], 879500)             # b149: 290,500
        self.assertEqual(q['close'], Decimal('0.185'))

    def test_ocg_keeps_its_ats_volume(self):
        q = self.parse(OCG_0928_CLOSE, 'OCG', 'T')
        self.assertEqual(q['volume'], 1625300)            # b149: 597,500
        self.assertEqual(q['close'], Decimal('0.305'))

    def test_venues_far_above_the_listing_row_are_kept(self):
        # A rule against the listing row alone would sit close to dropping these.
        q = self.parse(NCAU_0929_0942, 'NCAU', 'V')
        self.assertEqual(q['volume'], 85600)              # Omega 60.0K, TSX-V 9.0K
        q = self.parse(AXO_0929_0930, 'AXO', 'V')
        self.assertEqual(q['volume'], 1700)               # MatchNOW 1.5K, TSX-V 0.2K

    def test_a_lone_ats_trade_is_kept(self):
        # No TSX-V trade yet; Omega's 2.0K is infinitely more than the rest but under the floor.
        q = self.parse(QZM_0929_0930, 'QZM', 'V')
        self.assertEqual(q['volume'], 2000)               # b149: 0
        self.assertEqual(q['close'], Decimal('0.39'))     # the TSX-V last, unchanged

    def test_fetch_uses_the_rule(self):
        page = f'<html><body>{ASM_0929_0948}</body></html>'
        response = mock.Mock(text=page, raise_for_status=mock.Mock())
        with mock.patch.object(self.scraper.session, 'get', return_value=response) as get:
            q = self.scraper.fetch_quote_stockwatch('ASM', 'tsx')
        self.assertTrue(get.call_args[0][0].endswith('?T:ASM'))
        self.assertEqual(q['volume'], 120100)


class VolumeFallbackTests(SimpleTestCase):
    """What the parser does when the table is not a total and its parts."""

    def setUp(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper
        self.scraper = StockPriceScraper()

    def test_bad_print_is_caught_without_the_listing_row(self):
        soup = _table(ABX_0928_CLOSE)
        soup.find('tr', class_='atsrowCABX-T').decompose()
        with self.assertLogs('mcp_servers.stock_price_scraper', 'WARNING'):
            q = self.scraper._parse_quote_table(soup, 'ABX', 'T')
        # The TSX's 3,379.6K is still inside the consolidated figure.
        self.assertEqual(q['volume'], 5216500)
        self.assertEqual(q['close'], Decimal('58.18'))    # consolidated last, as before

    def test_no_consolidated_volume_falls_back_to_the_listing_row(self):
        soup = _table(ABX_0928_CLOSE)
        soup.find('tr', class_='UpdCABX-').find('td', class_='UpdV').string = ''
        q = self.scraper._parse_quote_table(soup, 'ABX', 'T')
        self.assertEqual(q['volume'], 3379600)

    def test_parts_above_the_total_fall_back_to_the_listing_row(self):
        soup = _table(RPX_0928_1530)
        soup.find('tr', class_='UpdCRPX-').find('td', class_='UpdV').string = '400.0'
        q = self.scraper._parse_quote_table(soup, 'RPX', 'V')
        self.assertEqual(q['volume'], 290500)

    def test_missing_venue_rows_still_count_in_the_total(self):
        # RPX_0928_CLOSE keeps only the TSX-V and NEO rows of the eleven.
        q = self.scraper._parse_quote_table(_table(RPX_0928_CLOSE), 'RPX', 'V')
        self.assertEqual(q['volume'], 1263000)

    def test_thresholds(self):
        from mcp_servers.stock_price_scraper import StockPriceScraper as S
        vol = S._all_venue_volume
        # Exactly 10x the rest is kept; just over is left out.
        self.assertEqual(vol(11_000_000, [('Alpha - A', 10_000_000)], 1_000_000), 11_000_000)
        self.assertEqual(vol(11_000_100, [('Alpha - A', 10_000_100)], 1_000_000), 1_000_000)
        # A lone venue row up to the floor is kept, over it is not.
        self.assertEqual(vol(1_000_000, [('Omega - O', 1_000_000)], 0), 1_000_000)
        self.assertEqual(vol(1_000_100, [('Omega - O', 1_000_100)], 0), 0)
        # Rounding can put a row a little over the total; the result never goes negative.
        self.assertEqual(vol(5_000_000, [('Alpha - A', 5_000_050)], 0), 0)
        # No listing row and parts that do not add up: the consolidated figure, as before.
        self.assertEqual(vol(5_000, [('Alpha - A', 9_000)], None), 5_000)
        self.assertEqual(vol(0, [], None), 0)
        self.assertEqual(vol(0, [('Omega - O', 0)], 0), 0)

    def test_listing_exchange_row_is_never_judged(self):
        # RPX at 15:30 with its TSX-V row raised to 20,000.0K: 34x the other
        # venues' 589.0K, so it would pass as a bad print if it were a candidate.
        def page(quote_names_exchange):
            soup = _table(RPX_0928_1530)
            soup.find('tr', class_='UpdCRPX-').find('td', class_='UpdV').string = '20,589.0'
            soup.find('tr', class_='atsrowCRPX-V').find('td', class_='UpdV').string = '20,000.0'
            if not quote_names_exchange:
                soup.find('tr', class_='UpdCRPX-').find('td', class_='sym').find('span').string = ''
            return soup
        # Found as the listing row, it is not a candidate.
        q = self.scraper._parse_quote_table(page(True), 'RPX', 'V')
        self.assertEqual(q['volume'], 20589000)
        # Stored under the wrong exchange and the quote not naming its own, no
        # row is known to be the listing row: the consolidated figure stands.
        q = self.scraper._parse_quote_table(page(False), 'RPX', 'T')
        self.assertEqual(q['volume'], 20589000)
        self.assertEqual(q['close'], Decimal('0.19'))     # the consolidated last (TSX-V: 0.185)

    def test_volume_is_rounded_not_truncated(self):
        # float('32.3') * 1000 is 32299.999...; int() stored 32,299 shares.
        self.assertEqual(self.scraper._parse_volume('32.3'), 32300)
        self.assertEqual(self.scraper._parse_volume('1,024.1'), 1024100)
