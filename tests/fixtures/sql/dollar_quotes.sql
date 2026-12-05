-- semicolons inside the body must not split the statement
DO $body$
BEGIN
    UPDATE t SET a = 'x;y';
    CREATE TABLE inside_body (id int);
END
$body$;

CREATE TABLE after_body (id int);
