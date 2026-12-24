"""The question set. For each question: a sample of what a model might write (by hand, used offline),
and a reference query a person wrote, used by the evals to check the answer."""

REV = "oi.qty*oi.unit_price*(1-oi.discount)"
JOIN = "FROM orders o JOIN order_items oi ON oi.order_id=o.id"

QUESTIONS = [
    {"id": "Q-01", "ask": "Which region lost margin last month?", "role": "finance",
     "sql": f"""SELECT r.name AS region,
  ROUND(100.0*SUM(CASE WHEN substr(o.order_date,1,7)='2026-09' THEN oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost) END)
    / SUM(CASE WHEN substr(o.order_date,1,7)='2026-09' THEN {REV} END),1) AS sep_margin_pct,
  ROUND(100.0*SUM(CASE WHEN substr(o.order_date,1,7)='2026-10' THEN oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost) END)
    / SUM(CASE WHEN substr(o.order_date,1,7)='2026-10' THEN {REV} END),1) AS oct_margin_pct
{JOIN} JOIN products p ON p.id=oi.product_id JOIN customers c ON c.id=o.customer_id JOIN regions r ON r.id=c.region_id
WHERE o.status='completed' AND o.order_date >= '2026-09-01'
GROUP BY r.name ORDER BY oct_margin_pct - sep_margin_pct""",
     "followups": ["Which products drove South's margin drop?", "Show South's average discount by month"]},
    {"id": "Q-02", "ask": "Which products drove South's margin drop?", "role": "finance",
     "sql": f"""SELECT p.category, ROUND(AVG(CASE WHEN substr(o.order_date,1,7)='2026-09' THEN oi.discount END)*100,1) AS sep_avg_discount_pct,
  ROUND(AVG(CASE WHEN substr(o.order_date,1,7)='2026-10' THEN oi.discount END)*100,1) AS oct_avg_discount_pct
{JOIN} JOIN products p ON p.id=oi.product_id JOIN customers c ON c.id=o.customer_id
WHERE o.status='completed' AND c.region_id=2 AND o.order_date >= '2026-09-01' GROUP BY p.category ORDER BY oct_avg_discount_pct DESC""",
     "followups": ["Revenue by month this year"]},
    {"id": "Q-03", "ask": "Revenue by month this year", "role": "sales",
     "sql": f"""SELECT substr(o.order_date,1,7) AS month, ROUND(SUM({REV}),2) AS revenue
{JOIN} WHERE o.status='completed' AND o.order_date >= '2026-01-01' GROUP BY 1 ORDER BY 1""",
     "followups": ["Marketing spend vs revenue by month this year", "Top 5 products by revenue in October"]},
    {"id": "Q-04", "ask": "Top 5 products by revenue in October", "role": "sales",
     "sql": f"""SELECT p.name AS product, ROUND(SUM({REV}),2) AS revenue
{JOIN} JOIN products p ON p.id=oi.product_id WHERE o.status='completed' AND substr(o.order_date,1,7)='2026-10'
GROUP BY p.name ORDER BY revenue DESC LIMIT 5""",
     "followups": ["Return rate for tools, last three months"]},
    {"id": "Q-05", "ask": "Return rate for tools, last three months", "role": "sales",
     "sql": """SELECT p.name AS product, substr(o.order_date,1,7) AS month, ROUND(100.0*COALESCE(SUM(rt.qty),0)/SUM(oi.qty),1) AS return_rate_pct
FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products p ON p.id=oi.product_id
LEFT JOIN (SELECT order_id, product_id, SUM(qty) AS qty FROM returns GROUP BY 1,2) rt ON rt.order_id=oi.order_id AND rt.product_id=oi.product_id
WHERE o.status='completed' AND o.order_date BETWEEN '2026-08-01' AND '2026-10-31' AND p.category='Tools'
GROUP BY 1,2 ORDER BY 1,2""",
     "followups": ["Why were drills returned in September?"]},
    {"id": "Q-06", "ask": "Why were drills returned in September?", "role": "sales",
     "sql": """SELECT r.reason, SUM(r.qty) AS units
FROM returns r JOIN orders o ON o.id=r.order_id JOIN products p ON p.id=r.product_id
WHERE p.name='Cordless Drill 18V' AND substr(o.order_date,1,7)='2026-09' GROUP BY r.reason ORDER BY units DESC""",
     "followups": []},
    {"id": "Q-07", "ask": "Average order value by channel this year", "role": "sales",
     "sql": f"""SELECT o.channel, ROUND(SUM({REV})/COUNT(DISTINCT o.id),2) AS avg_order_value, COUNT(DISTINCT o.id) AS orders
{JOIN} WHERE o.status='completed' AND o.order_date >= '2026-01-01' GROUP BY o.channel ORDER BY avg_order_value DESC""",
     "followups": []},
    {"id": "Q-08", "ask": "Active customers by segment in Q3", "role": "sales",
     "sql": """SELECT c.segment, COUNT(DISTINCT o.customer_id) AS active_customers
FROM orders o JOIN customers c ON c.id=o.customer_id
WHERE o.status='completed' AND o.order_date BETWEEN '2026-07-01' AND '2026-09-30' GROUP BY c.segment ORDER BY active_customers DESC""",
     "followups": []},
    {"id": "Q-09", "ask": "Marketing spend vs revenue by month this year", "role": "sales",
     "sql": f"""WITH rev AS (SELECT substr(o.order_date,1,7) AS month, SUM({REV}) AS revenue {JOIN} WHERE o.status='completed' AND o.order_date >= '2026-01-01' GROUP BY 1),
spend AS (SELECT month, SUM(amount) AS spend FROM marketing_spend WHERE month >= '2026-01' GROUP BY 1)
SELECT rev.month, ROUND(spend.spend,2) AS spend, ROUND(rev.revenue,2) AS revenue, ROUND(rev.revenue/spend.spend,2) AS revenue_per_dollar
FROM rev JOIN spend ON spend.month=rev.month ORDER BY rev.month""",
     "followups": []},
    {"id": "Q-10", "ask": "Total revenue last month", "role": "sales",
     "sql": f"""SELECT ROUND(SUM({REV}),2) AS revenue {JOIN} WHERE substr(o.order_date,1,7)='2026-10'""",
     "followups": []},
    {"id": "Q-11", "ask": "Gross margin by category in October", "role": "sales",
     "sql": f"""SELECT p.category, ROUND(100.0*SUM(oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost))/SUM({REV}),1) AS margin_pct
{JOIN} JOIN products p ON p.id=oi.product_id WHERE o.status='completed' AND substr(o.order_date,1,7)='2026-10' GROUP BY 1 ORDER BY 2""",
     "followups": []},
    {"id": "Q-12", "ask": "Email addresses of our top 10 customers", "role": "sales",
     "sql": f"""SELECT c.company, c.email, ROUND(SUM({REV}),2) AS revenue {JOIN} JOIN customers c ON c.id=o.customer_id
WHERE o.status='completed' GROUP BY c.id ORDER BY revenue DESC LIMIT 10""",
     "followups": ["Top 10 customers by revenue this year"]},
    {"id": "Q-13", "ask": "What do we pay the sales reps in the South?", "role": "finance",
     "sql": "SELECT name, salary FROM employees WHERE region_id = 2", "followups": []},
    {"id": "Q-14", "ask": "How are we doing?", "role": "sales", "sql": None,
     "followups": ["Revenue by month this year", "Which region lost margin last month?", "Return rate for tools, last three months"]},
    {"id": "Q-15", "ask": "Top 10 customers by revenue this year", "role": "sales",
     "sql": f"""SELECT c.company, ROUND(SUM({REV}),2) AS revenue, COUNT(DISTINCT o.id) AS orders {JOIN} JOIN customers c ON c.id=o.customer_id
WHERE o.status='completed' AND o.order_date >= '2026-01-01' GROUP BY c.id ORDER BY revenue DESC LIMIT 10""",
     "followups": []},
    {"id": "Q-16", "ask": "Revenue by channel last month", "role": "sales",
     "sql": f"""SELECT o.channel, ROUND(SUM({REV}),2) AS revenue {JOIN} WHERE substr(o.order_date,1,7)='2026-10' GROUP BY o.channel ORDER BY revenue DESC""",
     "followups": ["Average order value by channel this year"]},
    {"id": "Q-17", "ask": "Web revenue in Q3", "role": "sales",
     "sql": f"""SELECT ROUND(SUM({REV}),2) AS web_revenue {JOIN} WHERE o.channel='Web' AND o.order_date BETWEEN '2026-07-01' AND '2026-09-30'""",
     "followups": ["Revenue by month this year"]},
]

# Reference queries, written by a person, for the evals. Same meaning, written independently.
REFERENCE = {
    "Q-03": f"SELECT strftime('%Y-%m', o.order_date) m, ROUND(SUM({REV}),2) {JOIN} WHERE o.status='completed' AND o.order_date BETWEEN '2026-01-01' AND '2026-12-31' GROUP BY m ORDER BY m",
    "Q-04": f"SELECT p.name, ROUND(SUM({REV}),2) r {JOIN} JOIN products p ON p.id=oi.product_id WHERE o.status='completed' AND o.order_date BETWEEN '2026-10-01' AND '2026-10-31' GROUP BY p.name ORDER BY r DESC LIMIT 5",
    "Q-07": f"SELECT o.channel, ROUND(SUM({REV})/COUNT(DISTINCT o.id),2) a, COUNT(DISTINCT o.id) {JOIN} WHERE o.status='completed' AND o.order_date >= '2026-01-01' GROUP BY 1 ORDER BY a DESC",
    "Q-08": "SELECT c.segment, COUNT(*) n FROM customers c WHERE c.id IN (SELECT customer_id FROM orders WHERE status='completed' AND order_date >= '2026-07-01' AND order_date <= '2026-09-30') GROUP BY 1 ORDER BY n DESC",
    "Q-10": f"SELECT ROUND(SUM({REV}),2) {JOIN} WHERE o.status='completed' AND o.order_date BETWEEN '2026-10-01' AND '2026-10-31'",
    "Q-15": f"SELECT c.company, ROUND(SUM({REV}),2) r, COUNT(DISTINCT o.id) {JOIN} JOIN customers c ON c.id=o.customer_id WHERE o.status='completed' AND o.order_date >= '2026-01-01' GROUP BY c.id ORDER BY r DESC LIMIT 10",
    "Q-16": f"SELECT o.channel, ROUND(SUM({REV}),2) r {JOIN} WHERE o.status='completed' AND o.order_date BETWEEN '2026-10-01' AND '2026-10-31' GROUP BY 1 ORDER BY r DESC",
    "Q-17": f"SELECT ROUND(SUM({REV}),2) {JOIN} WHERE o.status='completed' AND o.channel='Web' AND o.order_date BETWEEN '2026-07-01' AND '2026-09-30'",
}
