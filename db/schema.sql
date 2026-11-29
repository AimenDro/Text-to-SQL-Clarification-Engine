-- Text-to-SQL with a Clarification Engine — schema
-- A small Pakistani e-commerce database: customers, orders, payments.
-- Written in standard SQL so it loads in PostgreSQL (target) and SQLite
-- (used to verify the seed data offline in this repo's tests).
-- Amounts are in PKR.

CREATE TABLE customers (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    signup_date DATE NOT NULL,
    city        TEXT NOT NULL
);

CREATE TABLE orders (
    id           INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers (id),
    order_date   DATE NOT NULL,
    total_amount NUMERIC(10, 2) NOT NULL CHECK (total_amount > 0),
    status       TEXT NOT NULL CHECK (status IN ('completed', 'pending', 'cancelled'))
);

CREATE TABLE payments (
    id       INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id),
    amount   NUMERIC(10, 2) NOT NULL CHECK (amount > 0),
    method   TEXT NOT NULL CHECK (method IN ('JazzCash', 'Easypaisa', 'COD', 'Bank Transfer', 'Debit Card')),
    paid_at  TIMESTAMP NOT NULL
);
