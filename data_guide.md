# Sri Lanka public data - guide

## Tables

**districts**(district, province, latitude, longitude, note)
- 26 areas: the 25 districts plus Kalmunai, a health area (RDHS) inside Ampara district.
- Provinces: Western, Central, Southern, Northern, Eastern, North Western, North Central, Uva, Sabaragamuwa.

**dengue_cases**(district, year, week, week_start, week_end, cases)
- Weekly reported dengue cases per district, late 2006 to 13 Sept 2026.
- Use the `year` column for yearly totals: SUM(cases) WHERE year = 2023.

**weather_weekly**(district, week_end, rain_mm, avg_temp_c, avg_humidity_pct)
- Weather for the same weeks as dengue_cases. Join on (district, week_end).

**markets**(market_id, market, district, province, latitude, longitude)
- 44 food markets. One market is called 'National Average' and has no district.

**food_prices**(date, market_id, category, commodity, unit, price_type, price_flag, price_lkr, price_usd)
- Monthly prices, Jan 2004 to Sept 2025. date is the 15th of the month.
- price_lkr is Sri Lankan rupees per unit (usually KG). price_type is 'Retail' or 'Wholesale'.
- Exact commodity names, e.g. 'Rice (white)', 'Rice (red nadu)', 'Coconut', 'Eggs', 'Wheat flour'.

District spellings: Colombo, Gampaha, Nuwara Eliya, Hambantota, Monaragala, Mullaitivu, Kalmunai.

## Sources
- Dengue: Epidemiology Unit, Ministry of Health, Weekly Epidemiological Reports (via denguedatahub, GPL-3)
- Weather: Open-Meteo historical weather API (CC BY 4.0)
- Food prices: World Food Programme via HDX (CC BY-IGO)
