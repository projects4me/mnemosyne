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
        'status' => array(
            'name' => 'status',
            'type' => STATUS_TYPE,
            'length' => 10 * 2,
            'label' => 'LBL_' . 'STATUS',
        ),
    ),
);

return $models;
