<?php

/**
 * Projects4Me Copyright (c) 2026. Licensing : http://legal.projects4.me/LICENSE.txt. Do not remove this line
 */

/**
 * The list-friendly row of a doc's version history (Docs D-006). The snapshot itself is in Docversionstate, so
 * listing versions never carries the state. No auditBehavior and no softDeleteBehavior: version rows are immutable.
 * Reads are authorized by doc.get and creates by doccontent.update (permission map, D-075).
 */
$models['Docversion'] = array(
    'tableName' => 'docversion',
    'fts' => false,
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'label' => 'LBL_DOCVERSION_ID',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'identifier' => true
        ),
        'docId' => array(
            'name' => 'docId',
            'label' => 'LBL_DOCVERSION_DOC',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'projectId' => array(
            'name' => 'projectId',
            'label' => 'LBL_DOCVERSION_PROJECT',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
        'stateId' => array(
            'name' => 'stateId',
            'label' => 'LBL_DOCVERSION_STATE',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'kind' => array(
            'name' => 'kind',
            'label' => 'LBL_DOCVERSION_KIND',
            'type' => 'varchar',
            'length' => '20',
            'null' => false,
        ),
        'name' => array(
            'name' => 'name',
            'label' => 'LBL_DOCVERSION_NAME',
            'type' => 'varchar',
            'length' => '200',
            'null' => true,
        ),
        'byteSize' => array(
            'name' => 'byteSize',
            'label' => 'LBL_DOCVERSION_BYTE_SIZE',
            'type' => 'int',
            'null' => false,
            'default' => 0,
        ),
        'schemaVersion' => array(
            'name' => 'schemaVersion',
            'label' => 'LBL_DOCVERSION_SCHEMA_VERSION',
            'type' => 'int',
            'null' => false,
        ),
        'requestId' => array(
            'name' => 'requestId',
            'label' => 'LBL_DOCVERSION_REQUEST_ID',
            'type' => 'varchar',
            'length' => '36',
            'null' => true,
        ),
        'restoredFromId' => array(
            'name' => 'restoredFromId',
            'label' => 'LBL_DOCVERSION_RESTORED_FROM',
            'type' => 'varchar',
            'length' => '36',
            'null' => true,
            'relatedIdentifier' => true
        ),
        'createdUser' => array(
            'name' => 'createdUser',
            'label' => 'LBL_DOCVERSION_CREATED_USER',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'createdUserName' => array(
            'name' => 'createdUserName',
            'label' => 'LBL_DOCVERSION_CREATED_USER_NAME',
            'type' => 'varchar',
            'length' => '50',
            'null' => false,
            'linkedTo' => 'createdUser'
        ),
        'dateCreated' => array(
            'name' => 'dateCreated',
            'label' => 'LBL_DOCVERSION_DATE_CREATED',
            'type' => 'datetime',
            'null' => true,
        ),
        'deleted' => array(
            'name' => 'deleted',
            'label' => 'LBL_DOCVERSION_DELETED',
            'type' => 'bool',
            'length' => '1',
            'null' => false,
            'default' => 0,
            'acl' => false
        ),
    ),
    'indexes' => array(
        'id' => 'primary',
        'docIdDateCreated' => ['type' => 'index', 'columns' => ['docId', 'dateCreated']],
        'projectId' => 'INDEX',
        'stateId' => 'unique',
    ),
    'foriegnKeys' => array(

    ),
    'triggers' => array(

    ),
    'functions' => array(),
    'relationships' => array(
        'hasOne' => array(
            'doc' => array(
                'primaryKey' => 'docId',
                'relatedModel' => '\\Gaia\\MVC\\Models\\Doc',
                'relatedKey' => 'id'
            ),
            'project' => array(
                'primaryKey' => 'projectId',
                'relatedModel' => '\\Gaia\\MVC\\Models\\Project',
                'relatedKey' => 'id'
            ),
            'state' => array(
                'primaryKey' => 'stateId',
                'relatedModel' => '\\Gaia\\MVC\\Models\\Docversionstate',
                'relatedKey' => 'id'
            ),
            'createdBy' => array(
                'primaryKey' => 'createdUser',
                'relatedModel' => '\\Gaia\\MVC\\Models\\User',
                'relatedKey' => 'id'
            ),
        ),
    ),
    'behaviors' => array(
        'docversionBehavior',
        'dateCreatedBehavior',
        'createdUserBehavior',
    ),
    'acl' => [
        'groups' => ['Project'],
        'groupKeys' => [
            'Project' => 'projectId',
        ],
        'permissions' => [
            'get' => 'doc.get',
            'create' => 'doccontent.update',
        ],
    ],
);

return $models;
