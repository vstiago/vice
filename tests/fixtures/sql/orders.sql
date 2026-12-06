CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    amount REAL NOT NULL
);

CREATE INDEX idx_orders_customer ON orders(customer_id);

SELECT customer_id, SUM(amount)
FROM orders
WHERE customer_id = 42
GROUP BY customer_id;
