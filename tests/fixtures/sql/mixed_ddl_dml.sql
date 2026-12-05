BEGIN;
CREATE TABLE "workItems" (
    id varchar(36) NOT NULL,
    "dateCreated" timestamp DEFAULT now(),
    price numeric(10, 2),
    PRIMARY KEY (id)
);
INSERT INTO "workItems" (id) VALUES ('a');
ALTER TABLE "workItems" ADD COLUMN "ownerId" varchar(36) NOT NULL;
ALTER TABLE "workItems" RENAME COLUMN price TO cost;
ALTER TABLE "workItems" DROP COLUMN "dateCreated";
CREATE UNIQUE INDEX work_items_owner ON "workItems" ("ownerId");
ALTER TABLE elsewhere ADD COLUMN note text;
CREATE TABLE broken (id int,;
COMMIT;
