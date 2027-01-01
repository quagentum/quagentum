// Copyright (c) 2026 The Quagentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#ifndef BITCOIN_QT_TEST_NETWORKSTYLETESTS_H
#define BITCOIN_QT_TEST_NETWORKSTYLETESTS_H

#include <QObject>
#include <QTest>

class NetworkStyleTests : public QObject
{
    Q_OBJECT

private Q_SLOTS:
    void everyChainHasAStyle();
    void namesAreNotBitcoin();
};

#endif // BITCOIN_QT_TEST_NETWORKSTYLETESTS_H
