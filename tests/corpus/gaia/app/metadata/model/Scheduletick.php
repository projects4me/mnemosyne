<?php

/**
 * Projects4Me Copyright (c) 2026. Licensing : http://legal.projects4.me/LICENSE.txt. Do not remove this line
 */

/**
 * One tick of a named schedule, posted by Hermes (Schedules D-001). The unique (name, slot) index refuses a second
 * tick for the same slot, so a tick two Hermes replicas post is recorded once. Service only: Hermes creates and reads
 * its own ticks (Rbac D-076), `users` false closes it to user and agent tokens (Rbac D-077), and nothing stamps a
 * user. `serviceClientId` records the oauth client id of the poster. Ticks are not deleted.
 */
$models['Scheduletick'] = array(
    'tableName' => 'scheduleticks',
    'fts' => false,
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'label' => 'LBL_SCHEDULETICK_ID',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'identifier' => true
        ),
        'name' => array(
            'name' => 'name',
            'label' => 'LBL_SCHEDULETICK_NAME',
            'type' => 'varchar',
            'length' => '100',
            'null' => false,
        ),
        'slot' => array(
            'name' => 'slot',
            'label' => 'LBL_SCHEDULETICK_SLOT',
            'type' => 'datetime',
            'null' => false,
        ),
        'status' => array(
            'name' => 'status',
            'label' => 'LBL_SCHEDULETICK_STATUS',
            'type' => 'varchar',
            'length' => '20',
            'null' => false,
            'default' => 'received',
        ),
        'serviceClientId' => array(
            'name' => 'serviceClientId',
            'label' => 'LBL_SCHEDULETICK_SERVICE_CLIENT',
            'type' => 'varchar',
            'length' => '80',
            'null' => true,
            'system' => true,
        ),
        'dateCreated' => array(
            'name' => 'dateCreated',
            'label' => 'LBL_SCHEDULETICK_DATE_CREATED',
            'type' => 'datetime',
            'null' => true,
        ),
        'deleted' => array(
            'name' => 'deleted',
            'label' => 'LBL_SCHEDULETICK_DELETED',
            'type' => 'bool',
            'length' => '1',
            'null' => false,
            'default' => 0,
            'acl' => false
        ),
    ),
    'indexes' => array(
        'id' => 'primary',
        'name_slot' => array(
            'type' => 'unique',
            'columns' => array('name', 'slot'),
        ),
    ),
    'foriegnKeys' => array(

    ),
    'triggers' => array(

    ),
    'functions' => array(),
    'relationships' => array(),
    'behaviors' => array(
        'scheduletickBehavior',
        'dateCreatedBehavior',
    ),
    'acl' => [
        'users' => false,
        'service' => [
            'actions' => ['get', 'create'],
            'kinds' => ['hermes'],
            'filter' => 'Scheduletick.serviceClientId = :serviceClientId:',
            'fields' => ['name', 'slot'],
        ],
    ],
);

return $models;
