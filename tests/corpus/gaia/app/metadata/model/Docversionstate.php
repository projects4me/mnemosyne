<?php

/**
 * Projects4Me Copyright (c) 2026. Licensing : http://legal.projects4.me/LICENSE.txt. Do not remove this line
 */

/**
 * The immutable Yjs snapshot of a doc version (Docs D-006), kept apart from the Docversion row so listing versions
 * never carries the state. No auditBehavior: the state is large and must never be copied into the audit log. No
 * softDeleteBehavior: states are removed by hard delete. Reads are authorized by doc.get and creates by
 * doccontent.update (permission map, D-075).
 */
$models['Docversionstate'] = array(
    'tableName' => 'docversionstate',
    'fts' => false,
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'label' => 'LBL_DOCVERSIONSTATE_ID',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'identifier' => true
        ),
        'docId' => array(
            'name' => 'docId',
            'label' => 'LBL_DOCVERSIONSTATE_DOC',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'projectId' => array(
            'name' => 'projectId',
            'label' => 'LBL_DOCVERSIONSTATE_PROJECT',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
        'state' => array(
            'name' => 'state',
            'label' => 'LBL_DOCVERSIONSTATE_STATE',
            'type' => 'text',
            'null' => true,
        ),
        'byteSize' => array(
            'name' => 'byteSize',
            'label' => 'LBL_DOCVERSIONSTATE_BYTE_SIZE',
            'type' => 'int',
            'null' => false,
            'default' => 0,
        ),
        'createdUser' => array(
            'name' => 'createdUser',
            'label' => 'LBL_DOCVERSIONSTATE_CREATED_USER',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'createdUserName' => array(
            'name' => 'createdUserName',
            'label' => 'LBL_DOCVERSIONSTATE_CREATED_USER_NAME',
            'type' => 'varchar',
            'length' => '50',
            'null' => false,
            'linkedTo' => 'createdUser'
        ),
        'dateCreated' => array(
            'name' => 'dateCreated',
            'label' => 'LBL_DOCVERSIONSTATE_DATE_CREATED',
            'type' => 'datetime',
            'null' => true,
        ),
        'deleted' => array(
            'name' => 'deleted',
            'label' => 'LBL_DOCVERSIONSTATE_DELETED',
            'type' => 'bool',
            'length' => '1',
            'null' => false,
            'default' => 0,
            'acl' => false
        ),
    ),
    'indexes' => array(
        'id' => 'primary',
        'docId' => 'INDEX',
        'projectId' => 'INDEX',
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
            'createdBy' => array(
                'primaryKey' => 'createdUser',
                'relatedModel' => '\\Gaia\\MVC\\Models\\User',
                'relatedKey' => 'id'
            ),
        ),
    ),
    'behaviors' => array(
        'docversionstateBehavior',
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
