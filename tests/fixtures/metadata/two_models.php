<?php

$models['First'] = array(
    'tableName' => 'firsts',
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
    ),
);

$models['Second'] = [
    'tableName' => "seconds",
    'isView' => true,
    'fields' => [
        'id' => array(
            'name' => 'id',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
    ],
    'acl' => ['group' => false],
];

return $models;
