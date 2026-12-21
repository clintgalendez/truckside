-- Runs once, when the Compose database volume is first created. The test suite uses this
-- database and drops its schema on every run, so it is kept apart from the app's data.
CREATE DATABASE truckside_test;
