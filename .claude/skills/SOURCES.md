# מקורות הסקילים

כל הסקילים הועתקו מריפו ציבורי בקומיט קבוע, אחרי קריאת ה-SKILL.md והסקריפטים
(בדיקה שאין בהם קוד מוסתר, שליחת מידע לשרתים חשודים, קריאת סודות או הוראות שמנסות לעקוף את המשתמש).

| סקיל | מקור | קומיט | רישיון | שינויים |
|---|---|---|---|---|
| trader-* (11) | github.com/Jakeschincariol/day-trader-skill | 3d0f4ef | MIT | ללא |
| stock-research | github.com/xvary-research/claude-code-stock-analysis-skill | 6323f19 | MIT | הוסרה שורת פרסומת שנדרשה בכל תשובה; ה-User-Agent ל-SEC הוחלף (יש לשים בו אימייל שלך) |
| position-sizer, volatility-target-sizer, drawdown-circuit-breaker, backtest-expert | github.com/tradermonty/claude-trading-skills | 7e64ef4 | MIT | ללא |
| shekel-currency-converter, boi-economic-data | github.com/skills-il/tax-and-finance | 14b881e | MIT | ללא |
| portfolio-monster | נכתב לפרויקט הזה | | | |

נבדקו ולא הותקנו:
- staskh/trading_skills: כולל סקילים ששולחים פקודות אמיתיות ל-Interactive Brokers.
- himself65/finance-skills: מריץ פקודות shell אוטומטית כשהסקיל נטען, ומתקין חבילות בזמן ריצה.
- zubair-trabzada/ai-trading-claude: לוקח מספרים מחיפוש ברשת ולא ממקור נתונים.
- anthropics/financial-services: מיועד לעבודה מוסדית עם ספקי נתונים בתשלום.

הערות: חלק מהסקילים צריכים גישה לאתרים נוספים (sec.gov, boi.org.il ועוד). בסביבת הענן הנוכחית מותרים רק שרתי Yahoo Finance.
