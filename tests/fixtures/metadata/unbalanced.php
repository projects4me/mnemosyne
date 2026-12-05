<?php

$models['Broken'] = array(
    'tableName' => 'brokens',
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
    ),
    'behaviors' => array(
        'auditBehavior',
    ]
);

return $models;
